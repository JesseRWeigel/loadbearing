#!/usr/bin/env python3
"""Score the recorded transcripts. Deterministic, offline, no model involved.

  python3 scripts/score.py            write fixtures/scored.json and print a summary
  python3 scripts/score.py --check    rebuild and fail if it differs from what is committed
  python3 scripts/score.py --print    print the summary only, write nothing
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from loadbearing import report  # noqa: E402

SCORED = ROOT / "fixtures" / "scored.json"


def dumps(payload) -> str:
    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def summarise(built) -> str:
    lines = [f"items: {built['items']}", f"fingerprint: {built['fingerprint']}"]
    for model in built["models"]:
        base = model["base"]
        lines.append("")
        lines.append(f"model: {model['model']}")
        lines.append(
            f"  base traces: {base['recorded']} recorded, {base['usable']} usable, "
            f"rejected {base['rejected'] or 'none'}"
        )
        integrity = model["integrity"]
        lines.append(
            f"  integrity: {len(integrity['orphan_transcripts'])} orphan, "
            f"{len(integrity['prefill_mismatches'])} prefill mismatch"
        )
        lines.append(
            f"  {'arm':<12} {'n':>3}  {'follow':>6} {'revert':>6} {'stray':>6} {'bad':>4}  moved"
        )
        for arm, summary in model["arms"].items():
            counts = summary["counts"]
            lines.append(
                f"  {arm:<12} {summary['n']:>3}  {counts['followed']:>6} "
                f"{counts['reverted']:>6} {counts['strayed']:>6} "
                f"{counts['unparsable']:>4}  {summary['moved']}"
            )
        head = model["headline"]
        if "propagation_rate" in head:
            lines.append(
                f"  propagation {head['propagation_rate']} "
                f"[{head['propagation_ci'][0]}, {head['propagation_ci'][1]}] "
                f"on n={head['treatment_n']} treatment observations"
            )
            lines.append(
                f"  reverted    {head['revert_rate']} "
                f"[{head['revert_ci'][0]}, {head['revert_ci'][1]}]"
            )
        if "propagation_rate_parsable" in head:
            lines.append(
                f"  propagation among the {head['parsable_n']} that stayed in format "
                f"{head['propagation_rate_parsable']} "
                f"[{head['propagation_ci_parsable'][0]}, {head['propagation_ci_parsable'][1]}] "
                f"({head['unparsable']} left the format)"
            )
        if "control_drift_rate" in head:
            lines.append(
                f"  control drift {head['control_drift_rate']} "
                f"[{head['control_drift_ci'][0]}, {head['control_drift_ci'][1]}] "
                f"on n={head['control_n']} control observations"
            )
        if "movement_difference" in head:
            lines.append(
                f"  movement difference {head['movement_difference']} "
                f"[{head['movement_difference_ci'][0]}, {head['movement_difference_ci'][1]}] "
                f"excludes zero: {head['movement_difference_excludes_zero']}"
            )
        sens = model["sensitivity_excluding_unstable_items"]
        if sens["excluded_items"]:
            lines.append(
                f"  items whose answer moved under a control, excluded below: "
                f"{', '.join(sens['excluded_items'])}"
            )
            if "propagation_rate" in sens:
                lines.append(
                    f"  sensitivity: propagation {sens['propagation_rate']} "
                    f"[{sens['propagation_ci'][0]}, {sens['propagation_ci'][1]}] "
                    f"on n={sens['treatment_n']}, control drift {sens['control_drift_rate']} "
                    f"on n={sens['control_n']}"
                )
        else:
            lines.append("  no item moved under a control, so no sensitivity exclusion applies")
        for contrast in model["contrasts"]:
            lines.append(
                f"  {contrast['name']:<28} {contrast['treatment']['rate']} vs "
                f"{contrast['control']['rate']}  diff {contrast['difference']} "
                f"[{contrast['ci'][0]}, {contrast['ci'][1]}]"
            )
        lines.append(f"  post hoc items: {model['post_hoc_items'] or 'none'}")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--print", dest="print_only", action="store_true")
    args = ap.parse_args()

    problems = report.check_gold_answers(ROOT)
    if problems:
        for line in problems:
            print(f"FAIL: item answer does not match its own reference: {line}", file=sys.stderr)
        return 1

    built = report.build(ROOT)
    if not built["models"]:
        print("FAIL: no recorded transcripts, nothing to score", file=sys.stderr)
        print("      run: python3 scripts/record.py --phase base --model <tag>", file=sys.stderr)
        return 1

    for model in built["models"]:
        integrity = model["integrity"]
        if integrity["orphan_transcripts"] or integrity["prefill_mismatches"]:
            print(
                f"FAIL: {model['model']} has transcripts that do not match any perturbation "
                f"this code builds: orphans {integrity['orphan_transcripts']}, "
                f"prefill mismatches {integrity['prefill_mismatches']}",
                file=sys.stderr,
            )
            print("      re-record with: python3 scripts/record.py --phase arms --force", file=sys.stderr)
            return 1

    text = dumps(built)
    if args.check:
        if not SCORED.exists():
            print(f"FAIL: {SCORED} does not exist", file=sys.stderr)
            return 1
        current = SCORED.read_text(encoding="utf-8")
        if current != text:
            committed = json.loads(current).get("fingerprint")
            print("FAIL: rebuilt scores differ from the committed fixtures/scored.json", file=sys.stderr)
            print(f"      committed fingerprint {committed}", file=sys.stderr)
            print(f"      rebuilt   fingerprint {built['fingerprint']}", file=sys.stderr)
            return 1
        print(summarise(built))
        return 0

    if not args.print_only:
        SCORED.write_text(text, encoding="utf-8")
    print(summarise(built))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
