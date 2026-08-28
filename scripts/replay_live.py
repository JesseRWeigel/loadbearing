#!/usr/bin/env python3
"""Regenerate committed transcripts against a live model and require a match.

This is the only check in the project that needs Ollama running, and it is the
only one that can fail for a reason that is nobody's fault. It is therefore kept
out of the default verify run and never reported as a pass when it did not
execute. When it does run, an unreachable service is a FAILURE rather than a
skip, because a skipped check and a passing check read identically in a log.

What it establishes: that the committed evidence is reproducible from the model
it claims to come from, and that the raw ChatML prompt built by ``protocol`` is
still equivalent to what the server's own renderer produces.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from loadbearing import corpus, protocol  # noqa: E402

OLLAMA = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")


def post(path: str, body: dict, timeout: int):
    payload = dict(body)
    payload["keep_alive"] = "5m"
    request = urllib.request.Request(
        OLLAMA + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", type=int, default=3)
    ap.add_argument("--timeout", type=int, default=900)
    args = ap.parse_args()

    try:
        version = json.load(urllib.request.urlopen(OLLAMA + "/api/version", timeout=10))["version"]
    except (urllib.error.URLError, OSError) as exc:
        print(f"FAIL: cannot reach Ollama at {OLLAMA}: {exc}")
        print("      start it with `ollama serve`, or run verify.sh without --live,")
        print("      which scores every number in this repository from committed transcripts.")
        return 1
    print(f"ollama {version} at {OLLAMA}")

    models = corpus.recorded_models(ROOT)
    if not models:
        print("FAIL: no recorded transcripts to replay")
        return 1

    try:
        available = {m["name"] for m in json.load(
            urllib.request.urlopen(OLLAMA + "/api/tags", timeout=30))["models"]}
    except (urllib.error.URLError, OSError) as exc:
        print(f"FAIL: cannot list models: {exc}")
        return 1

    failures = 0
    for model in models:
        if model not in available:
            print(f"FAIL: {model} is recorded here but not pulled. Run: ollama pull {model}")
            failures += 1
            continue
        records = sorted(
            corpus.iter_transcripts(ROOT, model, "base"), key=lambda r: r["item_id"]
        )[: args.samples]
        arms = sorted(
            corpus.iter_transcripts(ROOT, model, "arms"), key=lambda r: (r["item_id"], r["arm"])
        )[: args.samples]
        for record in records + arms:
            label = f"{model} {record['item_id']}{'/' + record['arm'] if record['arm'] else ''}"
            try:
                out = post(protocol.ENDPOINT, record["request"], args.timeout)["response"]
            except (urllib.error.URLError, OSError) as exc:
                print(f"  FAIL {label}: request failed: {exc}")
                failures += 1
                continue
            if out == record["completion"]:
                print(f"  ok   {label}: reproduced byte for byte")
            else:
                print(f"  DIFF {label}: the live model no longer reproduces this transcript")
                print(f"       recorded: {record['completion'][:90]!r}")
                print(f"       live:     {out[:90]!r}")
                failures += 1

    print(f"live replay: {failures} mismatch(es)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
