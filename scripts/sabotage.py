#!/usr/bin/env python3
"""Break the measurement on purpose and require the checks to notice.

The three gate rule. A sabotage counts only if it

  1. APPLIES, meaning the edit actually changed a file,
  2. MOVES THE MEASURED OUTPUT, meaning the fingerprint of the rebuilt report
     differs from the baseline, and only then
  3. IS CAUGHT, meaning the checks exit nonzero.

Gate 2 is the one that lies. A harness that fingerprints anything carrying an
absolute path gets gate 2 for free for every sabotage, and a run of eleven
sabotages in this fleet once scored as proven while proving nothing. So a NULL
CONTROL runs first: the tree is copied unchanged into a differently named
directory and required to fingerprint identically. If it does not, the
measurement is a function of where the code lives and the whole run is void.

Guard sabotages invert gate 2. Code that is dormant when the input is correct,
such as the check that a perturbation touched exactly one field, cannot change
the output when it is disabled. For those the requirement is the opposite and
stricter: the fingerprint is UNCHANGED and the unit suite FAILS.

Anchors are checked for uniqueness before they are used. An anchor that appears
twice may be edited in a copy that nothing runs, which looks exactly like a
passing measurement.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent


class Sabotage:
    def __init__(self, name, path, anchor, replacement, mode, expect):
        self.name = name
        self.path = path
        self.anchor = anchor
        self.replacement = replacement
        self.mode = mode  # "attack" or "guard"
        self.expect = expect  # what the check should say


SABOTAGES = [
    Sabotage(
        "wilson_drops_the_continuity_term",
        "src/loadbearing/stats.py",
        "half = z * math.sqrt(p * (1.0 - p) / total + z2 / (4.0 * total * total)) / denom",
        "half = z * math.sqrt(p * (1.0 - p) / total) / denom",
        "attack",
        "every reported interval narrows, so a rate is quoted with more confidence than it earned",
    ),
    Sabotage(
        "wilson_centre_becomes_the_point_estimate",
        "src/loadbearing/stats.py",
        "centre = (p + z2 / (2.0 * total)) / denom",
        "centre = p",
        "attack",
        "the interval stops being a score interval and the boundary cases go degenerate",
    ),
    Sabotage(
        "newcombe_uses_a_pooled_normal_approximation",
        "src/loadbearing/stats.py",
        "lower = (p_a - p_b) - math.sqrt((p_a - l_a) ** 2 + (u_b - p_b) ** 2)",
        "lower = (p_a - p_b) - 1.96 * math.sqrt(0.25 / total_a + 0.25 / total_b)",
        "attack",
        "the difference interval no longer respects the boundaries the arms actually sit at",
    ),
    Sabotage(
        "reachability_treats_every_given_as_load_bearing",
        "src/loadbearing/trace.py",
        "        stack.extend(node.refs)",
        "        stack.extend(n.name for n in tr.nodes)",
        "attack",
        "the inert control disappears, because no quantity is ever unused",
    ),
    # A note on one that was removed. Widening the additive loop's operator set
    # from "+-" to "+-*/" applied cleanly and changed nothing, because term()
    # consumes every * and / before expression() can ever see one, so that branch
    # is unreachable for a multiplicative operator. It was inert rather than
    # undetected, so it was removed instead of being propped up, and the two
    # sabotages below break the evaluator in ways it can actually be broken.
    Sabotage(
        "expression_evaluator_loses_operator_precedence",
        "src/loadbearing/trace.py",
        "    def expression(self) -> Fraction:\n        value = self.term()",
        "    def expression(self) -> Fraction:\n        value = self.unary()",
        "attack",
        "an expression that opens with a product no longer parses, so entailed answers vanish",
    ),
    Sabotage(
        "multiplication_is_evaluated_as_addition",
        "src/loadbearing/trace.py",
        "                    value = value * rhs",
        "                    value = value + rhs",
        "attack",
        "every entailed answer is silently wrong, so followed and strayed swap places",
    ),
    Sabotage(
        "answer_extraction_recomputes_instead_of_reading",
        "src/loadbearing/trace.py",
        "    if REF.fullmatch(tr.answer_target):\n        return tr.by_name()[tr.answer_target].value\n    return Fraction(tr.answer_target)",
        "    return recompute(tr, {})",
        "attack",
        "a model that reverts by writing arithmetic that does not check out is silently repaired",
    ),
    Sabotage(
        "strayed_is_counted_as_followed",
        "src/loadbearing/scoring.py",
        "    if final == entailed and entailed != original:\n        outcome = FOLLOWED",
        "    if final != original:\n        outcome = FOLLOWED",
        "attack",
        "any movement counts as propagation, which is the exact overstatement to avoid",
    ),
    Sabotage(
        "controls_are_scored_as_treatments",
        "src/loadbearing/perturb.py",
        "CONTROL_ARMS = (\"inert_given\", \"noop_given\", \"noop_step\")",
        "CONTROL_ARMS = ()",
        "attack",
        "the control drift rate is computed over nothing",
    ),
    Sabotage(
        "the_inert_control_targets_a_load_bearing_given",
        "src/loadbearing/perturb.py",
        "    unused_givens = [g for g in givens if g.name not in bearing]",
        "    unused_givens = [g for g in givens if g.name in bearing]",
        "attack",
        "the control stops being a control and starts measuring the treatment",
    ),
    Sabotage(
        "the_step_cut_point_slips_by_one_line",
        "src/loadbearing/perturb.py",
        "                    tr, \"load_step\", \"treatment\", target, target.line_index, True",
        "                    tr, \"load_step\", \"treatment\", target, target.line_index + 1, True",
        "attack",
        "the model is handed a line it was supposed to write, so the arm no longer tests anything",
    ),
    Sabotage(
        "the_no_op_arm_quietly_changes_a_number",
        "src/loadbearing/perturb.py",
        "        out = \"the \" + label",
        "        out = \"the \" + label + \" 7\"",
        "attack",
        "the no op control stops being a no op, so the edit sensitivity floor is measured wrong",
    ),
    Sabotage(
        "surgical_check_stops_checking_where_the_edit_landed",
        "src/loadbearing/perturb.py",
        "    if start < lo or end > hi + (len(new_prefill) - len(base_prefill)):",
        "    if False:",
        "guard",
        "an edit outside the targeted field is accepted, so nothing proves a perturbation is surgical",
    ),
    Sabotage(
        "surgical_check_stops_counting_changed_lines",
        "src/loadbearing/perturb.py",
        "    if differing != [target_line_index]:",
        "    if False:",
        "guard",
        "a perturbation may change several lines and still be reported as one edit",
    ),
    Sabotage(
        "the_parser_stops_rejecting_prose",
        "src/loadbearing/trace.py",
        "            raise TraceError(f\"line {index} is not in the required format: {line!r}\")",
        "            continue",
        "attack",
        "a continuation full of prose parses as a trace and gets scored as if it were one",
    ),
    Sabotage(
        "internal_consistency_stops_being_checked",
        "src/loadbearing/trace.py",
        "        if computed != step.value:\n            bad.append(step.name)",
        "        if False:\n            bad.append(step.name)",
        "attack",
        "a base trace that contradicts itself is accepted as a correct trace to perturb",
    ),
    Sabotage(
        "the_gold_answer_check_stops_comparing",
        "src/loadbearing/report.py",
        "        if value != Fraction(item[\"answer\"]):",
        "        if value == Fraction(item[\"answer\"]) and False:",
        "guard",
        "an item whose stated answer is wrong is used as ground truth",
    ),
]


def run(cmd, cwd, env=None):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, env=env)


def fingerprint_of(tree: pathlib.Path):
    """Rebuild the report inside a tree and return its fingerprint.

    The command is run with a relative path from inside the tree, and nothing
    about the working directory enters the report, which is what the null control
    confirms rather than assumes.
    """
    built = run(
        [sys.executable, "-c",
         "import pathlib, sys; sys.path.insert(0, 'src');"
         " from loadbearing import report;"
         " print(report.build(pathlib.Path('.'))['fingerprint'])"],
        cwd=tree,
    )
    if built.returncode != 0:
        return None, built
    return built.stdout.strip(), built


def unit_suite(tree: pathlib.Path):
    return run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", ".", "-q"],
        cwd=tree,
        env={**os.environ, "PYTHONPATH": "src"},
    )


def checks(tree: pathlib.Path):
    """Everything verify.sh runs that could catch a sabotage, in one place."""
    results = {}
    results["unit"] = unit_suite(tree)
    results["score_check"] = run([sys.executable, "scripts/score.py", "--check"], cwd=tree)
    results["independent"] = run([sys.executable, "scripts/check_independent.py"], cwd=tree)
    return results


def caught(results) -> bool:
    return any(r.returncode != 0 for r in results.values())


def caught_by(results):
    return sorted(name for name, r in results.items() if r.returncode != 0)


def copy_tree(destination: pathlib.Path) -> None:
    shutil.copytree(
        ROOT,
        destination,
        ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"),
    )


def null_control(workdir: pathlib.Path):
    """An unchanged copy in a differently named directory must fingerprint identically."""
    target = workdir / "null-control-differently-named"
    copy_tree(target)
    return fingerprint_of(target)[0]


def apply_sabotage(tree: pathlib.Path, sabotage: Sabotage):
    path = tree / sabotage.path
    text = path.read_text(encoding="utf-8")
    occurrences = text.count(sabotage.anchor)
    if occurrences == 0:
        return False, "anchor not found"
    if occurrences > 1:
        # An anchor that appears more than once may be edited in a copy that
        # nothing runs, and the result looks exactly like a passing measurement.
        return False, f"anchor appears {occurrences} times, cannot target it"
    path.write_text(text.replace(sabotage.anchor, sabotage.replacement), encoding="utf-8")
    return True, "applied"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default="", help="write the result table here")
    ap.add_argument("--only", default="")
    args = ap.parse_args()

    with tempfile.TemporaryDirectory(prefix="loadbearing-sabotage-") as tmp:
        workdir = pathlib.Path(tmp)

        baseline_tree = workdir / "baseline"
        copy_tree(baseline_tree)
        baseline, detail = fingerprint_of(baseline_tree)
        if baseline is None:
            print("ABORT: the baseline tree does not score cleanly")
            print(detail.stdout)
            print(detail.stderr)
            return 1
        print(f"baseline fingerprint: {baseline}")

        null = null_control(workdir)
        if null != baseline:
            print("ABORT: null control fingerprint differs from the baseline")
            print(f"  baseline {baseline}")
            print(f"  null     {null}")
            print("  The measurement tracks the working directory rather than the code,")
            print("  gate 2 would pass for free for every sabotage, and this run is void.")
            return 1
        print(f"null control:         {null}  identical, gate 2 is meaningful")
        print()

        rows = []
        selected = [s for s in SABOTAGES if not args.only or s.name in args.only.split(",")]
        for sabotage in selected:
            tree = workdir / f"sab-{sabotage.name}"
            copy_tree(tree)
            applied, note = apply_sabotage(tree, sabotage)
            row = {
                "name": sabotage.name,
                "mode": sabotage.mode,
                "file": sabotage.path,
                "applied": applied,
                "note": note,
                "expect": sabotage.expect,
            }
            if not applied:
                row["verdict"] = "INVALID"
                rows.append(row)
                print(f"INVALID  {sabotage.name}: {note}")
                continue

            fingerprint, _ = fingerprint_of(tree)
            row["fingerprint"] = fingerprint
            moved = fingerprint != baseline
            row["moved_output"] = moved
            results = checks(tree)
            row["caught_by"] = caught_by(results)
            row["caught"] = caught(results)

            if sabotage.mode == "guard":
                # Dormant guard code cannot change the output on correct input.
                # A guard sabotage that does move the output was never a guard.
                if moved:
                    row["verdict"] = "RECLASSIFY"
                    verdict = "RECLASSIFY as an attack, it changed the output"
                elif results["unit"].returncode != 0:
                    row["verdict"] = "PROVEN"
                    verdict = f"PROVEN, output unchanged and the unit suite failed"
                else:
                    row["verdict"] = "SURVIVED"
                    verdict = "SURVIVED, nothing noticed the guard was gone"
            else:
                if not moved:
                    row["verdict"] = "INERT"
                    verdict = "INERT, the edit applied but the measurement did not move"
                elif row["caught"]:
                    row["verdict"] = "PROVEN"
                    verdict = f"PROVEN, caught by {', '.join(row['caught_by'])}"
                else:
                    row["verdict"] = "SURVIVED"
                    verdict = "SURVIVED, the measurement moved and nothing failed"
            rows.append(row)
            print(f"{row['verdict']:<11} {sabotage.name}")
            print(f"            {verdict}")

        proven = sum(1 for r in rows if r["verdict"] == "PROVEN")
        survived = [r["name"] for r in rows if r["verdict"] == "SURVIVED"]
        invalid = [r["name"] for r in rows if r["verdict"] in ("INVALID", "INERT", "RECLASSIFY")]
        print()
        print(f"sabotages: {len(rows)} run, {proven} proven, {len(survived)} survived, "
              f"{len(invalid)} invalid or inert")
        if args.json:
            pathlib.Path(args.json).write_text(
                json.dumps({"baseline": baseline, "null_control": null, "rows": rows},
                           indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        if survived:
            print(f"FAIL: survived: {survived}")
        if invalid:
            print(f"FAIL: invalid or inert: {invalid}")
        return 1 if (survived or invalid) else 0


if __name__ == "__main__":
    raise SystemExit(main())
