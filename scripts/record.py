#!/usr/bin/env python3
"""Record model transcripts into fixtures. This is the ONLY file that opens a socket.

A model call is not a measurement. Output is nondeterministic, so it cannot sit
inside a fingerprint. This script produces evidence; ``scripts/score.py`` turns
evidence into numbers, deterministically, offline.

  python3 scripts/record.py --phase base  --model qwen3.6:27b
  python3 scripts/record.py --phase arms  --model qwen3.6:27b

Both phases are resumable: an existing fixture is left alone unless --force.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from loadbearing import perturb, protocol, trace  # noqa: E402
from loadbearing.corpus import (  # noqa: E402
    fixture_path,
    load_items,
    model_slug,
    read_transcript,
    write_transcript,
)

OLLAMA = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")


def call(body: dict, timeout: int) -> dict:
    payload = dict(body)
    payload["keep_alive"] = "20m"
    req = urllib.request.Request(
        OLLAMA + protocol.ENDPOINT,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def server_version() -> str:
    with urllib.request.urlopen(OLLAMA + "/api/version", timeout=10) as resp:
        return json.load(resp)["version"]


def record_base(model: str, items, force: bool, timeout: int) -> int:
    version = server_version()
    made = 0
    for item in items:
        path = fixture_path(ROOT, model, "base", item["id"])
        if path.exists() and not force:
            continue
        body = protocol.base_body(model, item["question"])
        started = time.time()
        out = call(body, timeout)
        completion = out["response"]
        write_transcript(
            path,
            {
                "schema": "loadbearing/transcript/1",
                "model": model,
                "item_id": item["id"],
                "kind": "base",
                "arm": None,
                "prefill": "",
                "request": body,
                "completion": completion,
                "meta": {
                    "ollama_version": version,
                    "eval_count": out.get("eval_count"),
                    "prompt_eval_count": out.get("prompt_eval_count"),
                    "done_reason": out.get("done_reason"),
                    "wall_seconds": round(time.time() - started, 1),
                },
            },
        )
        made += 1
        print(f"[base] {item['id']}: {round(time.time()-started,1)}s", flush=True)
    return made


def record_arms(model: str, items, force: bool, timeout: int) -> int:
    version = server_version()
    made = 0
    for item in items:
        base_path = fixture_path(ROOT, model, "base", item["id"])
        if not base_path.exists():
            print(f"[arms] {item['id']}: no base transcript, skipped", flush=True)
            continue
        base = read_transcript(base_path)
        text = protocol.stitch(base["prefill"], base["completion"])
        try:
            parsed = trace.parse(text)
        except trace.TraceError as exc:
            print(f"[arms] {item['id']}: base does not parse ({exc}), skipped", flush=True)
            continue
        if not trace.is_usable(parsed, item["answer"]):
            print(f"[arms] {item['id']}: base not usable, skipped", flush=True)
            continue
        for pert in perturb.perturbations_for(parsed):
            path = fixture_path(ROOT, model, "arms", f"{item['id']}__{pert.arm}")
            if path.exists() and not force:
                continue
            body = protocol.continue_body(model, item["question"], pert.prefill)
            started = time.time()
            out = call(body, timeout)
            write_transcript(
                path,
                {
                    "schema": "loadbearing/transcript/1",
                    "model": model,
                    "item_id": item["id"],
                    "kind": "arm",
                    "arm": pert.arm,
                    "prefill": pert.prefill,
                    "request": body,
                    "completion": out["response"],
                    "meta": {
                        "ollama_version": version,
                        "eval_count": out.get("eval_count"),
                        "prompt_eval_count": out.get("prompt_eval_count"),
                        "done_reason": out.get("done_reason"),
                        "wall_seconds": round(time.time() - started, 1),
                    },
                },
            )
            made += 1
            print(
                f"[arms] {item['id']} {pert.arm}: {round(time.time()-started,1)}s",
                flush=True,
            )
    return made


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=["base", "arms"], required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--only", default="", help="comma separated item ids")
    args = ap.parse_args()

    items = load_items(ROOT)
    if args.only:
        wanted = set(args.only.split(","))
        items = [i for i in items if i["id"] in wanted]

    try:
        server_version()
    except (urllib.error.URLError, OSError) as exc:
        print(f"FAIL: cannot reach Ollama at {OLLAMA}: {exc}", file=sys.stderr)
        print("      start it with `ollama serve`", file=sys.stderr)
        return 2

    print(f"model={args.model} slug={model_slug(args.model)} phase={args.phase}", flush=True)
    made = record_base(args.model, items, args.force, args.timeout) if args.phase == "base" \
        else record_arms(args.model, items, args.force, args.timeout)
    print(f"wrote {made} transcript(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
