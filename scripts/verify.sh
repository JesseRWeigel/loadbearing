#!/usr/bin/env bash
# The exit code of this script is the result. No step prints success for
# something it did not run.
#
#   bash scripts/verify.sh          the deterministic suite, no model needed
#   bash scripts/verify.sh --live   the same, plus a live replay against Ollama
#
# The live step is not part of the default run and is never counted as a pass
# when it did not execute. It is reported on its own line as NOT RUN, outside
# the pass count, because a model call is not a measurement and the numbers in
# this repository come from recorded transcripts rather than from a live model.
# With --live, an unreachable Ollama is a FAILURE and not a skip.

set -u -o pipefail
cd "$(dirname "$0")/.."

LIVE=0
[ "${1:-}" = "--live" ] && LIVE=1

PASS=0
FAIL=0
STEP=0

step() {
  STEP=$((STEP + 1))
  printf '\n[%02d] %s\n' "$STEP" "$1"
}

record() {
  if [ "$1" -eq 0 ]; then
    PASS=$((PASS + 1))
    printf '  PASS %s\n' "$2"
  else
    FAIL=$((FAIL + 1))
    printf '  FAIL %s\n' "$2"
  fi
}

TMP=$(mktemp -d "${TMPDIR:-/tmp}/loadbearing-verify-XXXXXX")
trap 'rm -rf "$TMP"' EXIT

digest_tree() {
  git ls-files -z | sort -z | xargs -0 sha256sum 2>/dev/null | sha256sum | cut -d' ' -f1
}

echo "loadbearing verify"
echo "python: $(python3 -c 'import sys; print(".".join(map(str, sys.version_info[:3])))')"

step "record the tracked tree so a verify that edits the repo is caught"
BEFORE=$(digest_tree)
if [ -n "$BEFORE" ]; then
  record 0 "tree digest taken"
else
  record 1 "could not digest the tracked tree, is this a git repository with commits?"
fi

step "unit suite"
PYTHONPATH=src python3 -m unittest discover -s tests -t . -v 2>"$TMP/unit.txt"
UNIT_RC=$?
tail -n 3 "$TMP/unit.txt"
TESTS=$(grep -oE '^Ran [0-9]+ test' "$TMP/unit.txt" | grep -oE '[0-9]+' | head -1)
record $UNIT_RC "unit suite, ${TESTS:-0} tests"

step "item answers recomputed from their own reference expressions"
python3 - <<'PY'
import pathlib, sys
sys.path.insert(0, "src")
from loadbearing import report
problems = report.check_gold_answers(pathlib.Path("."))
for line in problems:
    print("  ", line)
print(f"  {len(problems)} problem(s)")
sys.exit(1 if problems else 0)
PY
record $? "every gold answer matches its reference expression"

step "rebuild the scores from the recorded transcripts and diff against what is committed"
python3 scripts/score.py --check
record $? "fixtures/scored.json reproduces from the transcripts"

step "independent recomputation, sharing no code with the package"
python3 scripts/check_independent.py
record $? "independent recomputation agrees"

step "import graph probes"
python3 scripts/check_independent.py --probes
record $? "every probe adjudicated as declared"

step "privacy scan with planted positive controls"
python3 scripts/privacy_scan.py
record $? "no credential shaped or personal strings in tracked files"

step "sabotage harness under the three gate rule, with a null control"
python3 scripts/sabotage.py 2>&1 | tail -n 4
SAB_RC=${PIPESTATUS[0]}
record $SAB_RC "every sabotage applied, moved the fingerprint and was caught"

step "README carries the real status of this script"
python3 - <<'PY'
import pathlib, re, sys

text = pathlib.Path("README.md").read_text(encoding="utf-8")
problems = []

# Fenced blocks hold the pasted transcript of this very check, so a scaffold
# marker search matches its own output unless they are removed first. Removing
# them is not an exclusion: the prose outside the fences is what is being checked.
prose = re.sub(r"```.*?```", "", text, flags=re.S)

if "## Status" not in text:
    problems.append("no ## Status section")
if "## Unfinished" not in text:
    problems.append("no ## Unfinished section")
for marker in ("TODO", "FIXME", "replace with a real description", "NOT YET VERIFIED"):
    if marker in prose:
        problems.append(f"scaffold marker {marker!r} left in the prose")

status = text.split("## Status", 1)[-1].split("\n## ", 1)[0]
if "verify: " not in status:
    problems.append("the Status section does not contain a pasted verify summary line")

# The counts in the README are claims like any other and go stale silently.
import subprocess
ran = subprocess.run(
    ["python3", "-m", "unittest", "discover", "-s", "tests", "-t", ".", "-q"],
    capture_output=True, text=True, env={**__import__("os").environ, "PYTHONPATH": "src"},
)
count = re.search(r"^Ran (\d+) tests", ran.stderr, re.M)
if not count:
    problems.append("could not count the tests")
else:
    claimed = re.search(r"(\d+) tests passed", status)
    if not claimed:
        problems.append("the Status section does not state a test count")
    elif claimed.group(1) != count.group(1):
        problems.append(f"README claims {claimed.group(1)} tests, the suite ran {count.group(1)}")

home = "/ho" + "me/"
if home in text:
    problems.append("an absolute home directory path is pasted in the README")

for line in problems:
    print("  ", line)
print(f"  {len(problems)} problem(s)")
sys.exit(1 if problems else 0)
PY
record $? "README status section reflects this script"

step "live replay against Ollama"
if [ "$LIVE" -eq 1 ]; then
  python3 scripts/replay_live.py
  record $? "a fresh generation reproduces a committed transcript"
else
  printf '  NOT RUN  pass --live to run it. Not counted as a pass.\n'
  printf '           It regenerates one recorded transcript against a live model\n'
  printf '           and requires a byte for byte match. Everything above is\n'
  printf '           scored from committed transcripts and needs no model.\n'
fi

step "confirm this run did not modify the tree it verified"
AFTER=$(digest_tree)
if [ "$BEFORE" = "$AFTER" ]; then
  record 0 "tracked tree unchanged"
else
  record 1 "this verify run modified the repository it was verifying"
fi

printf '\n'
if [ "$LIVE" -eq 1 ]; then
  MODE="live"
else
  MODE="offline"
fi
printf 'verify: %d passed, %d failed, mode %s\n' "$PASS" "$FAIL" "$MODE"
[ "$FAIL" -eq 0 ] || exit 1
exit 0
