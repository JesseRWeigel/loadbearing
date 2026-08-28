#!/usr/bin/env python3
"""Scan every tracked file for credential shaped and personal strings.

Three things this scanner does that a `git grep` sweep does not.

It reads bytes in Python. git and grep classify a file containing a NUL byte as
binary and skip it entirely, and a skipped file reports exactly the same "clean"
as a file that was read and found innocent. One of the positive controls below
carries a NUL byte next to a planted credential for that reason.

Its patterns are assembled from fragments, so the pattern list does not match
itself and the scanner cannot flag its own source.

It has controls on both sides. A scanner that reads nothing is silent in the same
way as a clean tree, so planted credentials must be found, clean lookalikes must
not be, and a tree with almost no tracked files is a failure rather than a pass.
"""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
CONTROLS = ROOT / "fixtures" / "privacy_controls"
MIN_TRACKED_FILES = 25

# Fragments, never whole literals. Case sensitive where the real format is:
# AWS key ids are uppercase by definition, and a case insensitive sweep matches
# ordinary base64 such as AkiAqaMkgIem1yaUXNKiJ2M inside an embedded image.
PATTERNS = [
    ("github token", re.compile(("gh" + "p_") + r"[A-Za-z0-9]{36}")),
    ("github fine grained token", re.compile(("git" + "hub_pat_") + r"[A-Za-z0-9_]{20,}")),
    ("openai key", re.compile(("s" + "k-") + r"[A-Za-z0-9]{32,}")),
    ("openrouter key", re.compile(("s" + "k-or-v1-") + r"[0-9a-f]{64}")),
    ("aws access key id", re.compile(("AK" + "IA") + r"[0-9A-Z]{16}")),
    ("google api key", re.compile(("AI" + "za") + r"[0-9A-Za-z_\-]{35}")),
    ("slack token", re.compile(("xo" + "x") + r"[baprs]-[0-9A-Za-z-]{10,}")),
    ("private key block", re.compile(("---" + "--BEGIN ") + r"[A-Z ]*PRIVATE KEY" + ("---" + "--"))),
    ("home directory path", re.compile(("/ho" + "me/") + r"[a-z][a-z0-9_.-]*")),
    ("email address", re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")),
]

SKIP_DIRECTORIES = {".git"}


def scan_bytes(data: bytes):
    """Findings in one blob. Decoded permissively so a NUL cannot hide a match."""
    text = data.decode("utf-8", errors="replace")
    found = []
    for name, pattern in PATTERNS:
        for match in pattern.finditer(text):
            found.append((name, match.group(0)))
    return found


def scan_file(path: pathlib.Path):
    try:
        return scan_bytes(path.read_bytes())
    except OSError as exc:
        raise SystemExit(f"FAIL: cannot read {path}: {exc}")


def tracked_files():
    result = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise SystemExit("FAIL: git ls-files failed, this is not a git repository")
    names = [n for n in result.stdout.decode("utf-8").split("\0") if n]
    return [ROOT / name for name in names if not set(pathlib.Path(name).parts) & SKIP_DIRECTORIES]


FILL_ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
UPPER_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
HEX_ALPHABET = "0123456789abcdef"


def expand(template: str) -> str:
    """Turn a committed template into a complete credential shaped string.

    No complete credential pattern ever exists on disk in the repository, because
    GitHub push protection rejects a synthetic key that matches a real format and
    it scans full history, so a later fix does not help.
    """

    def fill(match):
        kind, length = match.group(1), int(match.group(2))
        alphabet = {"FILL": FILL_ALPHABET, "UPFILL": UPPER_ALPHABET, "HEXFILL": HEX_ALPHABET}[kind]
        return "".join(alphabet[i % len(alphabet)] for i in range(length))

    text = re.sub(r"\{(FILL|UPFILL|HEXFILL):(\d+)\}", fill, template)
    return text.replace("{NUL}", "\0")


def run_positive_controls() -> int:
    templates = sorted(CONTROLS.glob("positive_*.txt"))
    if len(templates) < 4:
        print(f"FAIL: expected at least 4 positive controls, found {len(templates)}")
        return 1
    failures = 0
    with tempfile.TemporaryDirectory(prefix="loadbearing-privacy-") as tmp:
        for template in templates:
            expected = template.read_text(encoding="utf-8").splitlines()[0]
            if not expected.startswith("# EXPECT "):
                print(f"FAIL: {template.name} does not declare its expected finding")
                failures += 1
                continue
            wanted = expected[len("# EXPECT ") :].strip()
            planted = pathlib.Path(tmp) / (template.stem + ".planted")
            planted.write_bytes(expand(template.read_text(encoding="utf-8")).encode("utf-8"))
            names = {name for name, _ in scan_file(planted)}
            if wanted in names:
                print(f"  ok    {template.name:<34} found {wanted}")
            else:
                print(f"  MISS  {template.name:<34} expected {wanted}, found {sorted(names) or 'nothing'}")
                failures += 1
    return failures


def run_negative_controls() -> int:
    files = sorted(CONTROLS.glob("negative_*.txt"))
    if len(files) < 3:
        print(f"FAIL: expected at least 3 negative controls, found {len(files)}")
        return 1
    failures = 0
    for path in files:
        findings = [f for f in scan_file(path) if not path.name.startswith("negative_")
                    or f[0] not in _allowed(path)]
        if findings:
            print(f"  FALSE POSITIVE {path.name}: {findings}")
            failures += 1
        else:
            print(f"  ok    {path.name:<34} no false positive")
    return failures


def _allowed(path: pathlib.Path):
    """Findings a negative control is permitted to produce, declared in its header."""
    first = path.read_text(encoding="utf-8").splitlines()[0]
    if first.startswith("# ALLOW "):
        return {part.strip() for part in first[len("# ALLOW ") :].split(",") if part.strip()}
    return set()


def untracked_controls(files) -> list:
    """Control files that exist on disk but are not committed.

    A control that is not tracked is a control that does not exist in a fresh
    clone, and the scan there runs with fewer controls while reporting the same
    success. This project shipped exactly that bug: the scaffold .gitignore rule
    `*secret*` matched negative_prose_about_secrets.txt, so a clone had two
    negative controls where the working tree had three, and only running verify
    from a fresh clone showed it.
    """
    tracked = {path.resolve() for path in files}
    return sorted(
        path.name for path in CONTROLS.glob("*.txt") if path.resolve() not in tracked
    )


def main() -> int:
    files = tracked_files()
    print(f"tracked files scanned: {len(files)}")
    missing = untracked_controls(files)
    if missing:
        print(f"FAIL: control files present on disk but not tracked by git: {missing}")
        print("      a fresh clone would run this scan with fewer controls and still pass")
        return 1
    if len(files) < MIN_TRACKED_FILES:
        print(
            f"FAIL: only {len(files)} tracked files, below the floor of {MIN_TRACKED_FILES}. "
            "Before the first commit git ls-files returns nothing and this scan passes "
            "without opening a file."
        )
        return 1

    control_names = {p.name for p in CONTROLS.glob("*.txt")}
    failures = 0
    for path in files:
        if path.name in control_names and path.parent == CONTROLS:
            continue
        findings = scan_file(path)
        if findings:
            for name, text in findings:
                print(f"FAIL: {path.relative_to(ROOT)}: {name}: {text[:16]}...")
            failures += 1

    print("positive controls (a planted credential must be found):")
    failures += run_positive_controls()
    print("negative controls (a clean lookalike must not be flagged):")
    failures += run_negative_controls()

    if failures:
        print(f"privacy scan: {failures} failure(s)")
        return 1
    print("privacy scan: clean")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
