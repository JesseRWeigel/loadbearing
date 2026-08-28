#!/usr/bin/env python3
"""Recompute the headline numbers without touching the package that produced them.

A validator that shares code with the thing it validates cannot catch that code's
bugs. This file therefore imports nothing from ``loadbearing`` and never puts
``src`` on ``sys.path``. It proves that about itself by walking its own import
graph with ``ast`` before it does anything else, and it can adjudicate any other
file the same way, which is what the probes under ``scripts/probes/`` exercise.

Where the package uses one method, this file deliberately uses another:

  package                          here
  ------------------------------   ---------------------------------------------
  recursive descent expression     shunting yard to RPN, then a stack machine
  parser
  forward re-evaluation of the     symbolic inlining of every step into a single
  step graph under an override     expression over GIVEN names, then substitution
  reachability by walking refs     a GIVEN is load bearing iff its name survives
  from the ANSWER node             into the inlined expression
  closed form Wilson interval      bisection on the score equation itself
  the recorded perturbation        the perturbation recovered by diffing the arm
  record                           prefill against the base trace

Usage:
  python3 scripts/check_independent.py              recompute and compare
  python3 scripts/check_independent.py --probes     adjudicate scripts/probes/
  python3 scripts/check_independent.py --adjudicate FILE
"""

from __future__ import annotations

import argparse
import ast
import json
import math
import pathlib
import re
import sys
from fractions import Fraction

ROOT = pathlib.Path(__file__).resolve().parent.parent
PACKAGE = "loadbearing"

# --------------------------------------------------------------------------
# import graph adjudication
# --------------------------------------------------------------------------


def adjudicate(path: pathlib.Path):
    """Return (verdict, reasons) where verdict is 'accept' or 'refuse'.

    A grep is satisfied by a comment and blind to ``importlib.import_module``, so
    this walks the syntax tree instead. Anything that puts a directory on the
    import path is refused outright: that is the mechanism by which a file that
    looks clean reaches a sibling package.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    reasons = []

    def touches(name) -> bool:
        return isinstance(name, str) and (name == PACKAGE or name.startswith(PACKAGE + "."))

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if touches(alias.name):
                    reasons.append(f"line {node.lineno}: import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                reasons.append(f"line {node.lineno}: relative import cannot be proved safe")
            elif touches(node.module):
                reasons.append(f"line {node.lineno}: from {node.module} import ...")
        elif isinstance(node, ast.Call):
            func = node.func
            dotted = _dotted(func)
            if dotted in ("sys.path.insert", "sys.path.append", "sys.path.extend"):
                reasons.append(f"line {node.lineno}: {dotted} can reach the package")
            if dotted in ("__import__", "importlib.import_module", "import_module"):
                if not node.args:
                    reasons.append(f"line {node.lineno}: {dotted}() with no argument")
                elif not isinstance(node.args[0], ast.Constant):
                    reasons.append(
                        f"line {node.lineno}: {dotted}() with a computed name cannot be proved safe"
                    )
                elif touches(node.args[0].value):
                    reasons.append(f"line {node.lineno}: {dotted}({node.args[0].value!r})")
    return ("refuse" if reasons else "accept"), reasons


def _dotted(node) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def self_check() -> None:
    verdict, reasons = adjudicate(pathlib.Path(__file__))
    if verdict != "accept":
        raise SystemExit(f"FAIL: this checker reaches the package under test: {reasons}")
    if PACKAGE in sys.modules:
        raise SystemExit(f"FAIL: {PACKAGE} is already imported in this interpreter")
    for entry in sys.path:
        if entry and (pathlib.Path(entry) / PACKAGE).is_dir():
            raise SystemExit(f"FAIL: {PACKAGE} is importable from sys.path entry {entry}")


def run_probes() -> int:
    """Every probe declares its expected verdict on its own first line."""
    directory = ROOT / "scripts" / "probes"
    probes = sorted(directory.glob("*.py"))
    if len(probes) < 6:
        print(f"FAIL: expected at least 6 probes in {directory}, found {len(probes)}")
        return 1
    failures = 0
    for probe in probes:
        first = probe.read_text(encoding="utf-8").splitlines()[0].strip()
        if "MUST BE REFUSED" in first:
            expected = "refuse"
        elif "MUST BE ACCEPTED" in first:
            expected = "accept"
        else:
            print(f"FAIL: {probe.name} does not declare a verdict on its first line")
            failures += 1
            continue
        verdict, reasons = adjudicate(probe)
        status = "ok" if verdict == expected else "WRONG"
        if verdict != expected:
            failures += 1
        detail = reasons[0] if reasons else "no package reference found"
        print(f"  {status:<5} {probe.name:<34} expected {expected:<6} got {verdict:<6} {detail}")
    print(f"probes: {len(probes)} adjudicated, {failures} wrong")
    return 1 if failures else 0


# --------------------------------------------------------------------------
# an independent trace reader
# --------------------------------------------------------------------------

GIVEN_RE = re.compile(r"^\s*(G\d+)\s*=\s*(-?[0-9.]+)\s*(?:;(.*))?$")
STEP_RE = re.compile(r"^\s*(S\d+)\s*=\s*(.+?)\s*=\s*(-?[0-9.]+)\s*(?:;(.*))?$")
ANSWER_RE = re.compile(r"^\s*ANSWER\s*=\s*([GS]\d+)\s*$")


class Bad(Exception):
    pass


def read_trace(text):
    """Return (order, values, exprs, answer_ref). Raises Bad on anything unexpected."""
    order, values, exprs, answer = [], {}, {}, None
    for line in text.split("\n"):
        if not line.strip():
            continue
        if answer is not None:
            raise Bad("content after ANSWER")
        if line.strip() in ("GIVEN:", "STEPS:"):
            continue
        hit = ANSWER_RE.match(line)
        if hit:
            answer = hit.group(1)
            continue
        hit = STEP_RE.match(line)
        if hit:
            name, expr, value = hit.group(1), hit.group(2), hit.group(3)
            if name in values:
                raise Bad(f"duplicate {name}")
            order.append(name)
            values[name] = Fraction(value)
            exprs[name] = expr
            continue
        hit = GIVEN_RE.match(line)
        if hit:
            name, value = hit.group(1), hit.group(2)
            if name in values:
                raise Bad(f"duplicate {name}")
            order.append(name)
            values[name] = Fraction(value)
            continue
        raise Bad(f"unreadable line {line!r}")
    if answer is None:
        raise Bad("no ANSWER line")
    if answer not in values:
        raise Bad("ANSWER points nowhere")
    if not exprs:
        raise Bad("no steps")
    if not any(name.startswith("G") for name in order):
        raise Bad("no givens")

    # Every GIVEN must precede every STEP. The rule matters because the given
    # arms cut the trace after the last GIVEN line, and a GIVEN sitting below a
    # step would put part of the model's own reasoning inside the prefill, which
    # is a different experiment. Checked here by comparing positions in the
    # collected order rather than by tracking a flag while reading, so the two
    # implementations of the rule share nothing but the rule.
    positions = {name: i for i, name in enumerate(order)}
    given_positions = [i for name, i in positions.items() if name.startswith("G")]
    step_positions = [i for name, i in positions.items() if name.startswith("S")]
    if max(given_positions) > min(step_positions):
        raise Bad("a GIVEN line appears after a STEP line")

    for name, expr in exprs.items():
        for ref in TOKEN_RE.findall(expr):
            if re.fullmatch(r"[GS]\d+", ref) and positions.get(ref, len(order)) >= positions[name]:
                raise Bad(f"{name} refers forward to {ref}")
    return order, values, exprs, answer


# --- shunting yard, a different algorithm from the package's recursive descent ---

PREC = {"+": 1, "-": 1, "*": 2, "/": 2}
TOKEN_RE = re.compile(r"[GS]\d+|\d+\.\d+|\d+|[()+\-*/]")


def to_rpn(expr: str):
    tokens = TOKEN_RE.findall(expr)
    if "".join(expr.split()) != "".join(tokens):
        raise Bad(f"expression {expr!r} contains something unexpected")
    out, ops, prev = [], [], None
    for token in tokens:
        if token in PREC:
            if token == "-" and prev in (None, "(", *PREC):
                out.append("0")  # unary minus as 0 - x
            while ops and ops[-1] in PREC and PREC[ops[-1]] >= PREC[token]:
                out.append(ops.pop())
            ops.append(token)
        elif token == "(":
            ops.append(token)
        elif token == ")":
            while ops and ops[-1] != "(":
                out.append(ops.pop())
            if not ops:
                raise Bad("unbalanced parenthesis")
            ops.pop()
        else:
            out.append(token)
        prev = token
    while ops:
        top = ops.pop()
        if top == "(":
            raise Bad("unbalanced parenthesis")
        out.append(top)
    return out


def eval_rpn(rpn, env):
    stack = []
    for token in rpn:
        if token in PREC:
            if len(stack) < 2:
                raise Bad("malformed expression")
            right, left = stack.pop(), stack.pop()
            if token == "+":
                stack.append(left + right)
            elif token == "-":
                stack.append(left - right)
            elif token == "*":
                stack.append(left * right)
            else:
                if right == 0:
                    raise Bad("division by zero")
                stack.append(left / right)
        elif re.fullmatch(r"[GS]\d+", token):
            if token not in env:
                raise Bad(f"unknown name {token}")
            stack.append(env[token])
        else:
            stack.append(Fraction(token))
    if len(stack) != 1:
        raise Bad("malformed expression")
    return stack[0]


def inline(name, exprs, stop_at=None) -> str:
    """Expand a step into one expression over GIVEN names, and optionally one step.

    Textual substitution rather than numeric evaluation. Whatever survives into
    the result is what the answer genuinely depends on, so this recovers the load
    bearing set as a side effect of computing the value.
    """
    if name == stop_at or name not in exprs:
        return name
    parts = []
    for token in TOKEN_RE.findall(exprs[name]):
        if re.fullmatch(r"S\d+", token):
            parts.append("(" + inline(token, exprs, stop_at) + ")")
        else:
            parts.append(token)
    return " ".join(parts)


# --------------------------------------------------------------------------
# Wilson by bisection rather than by the closed form
# --------------------------------------------------------------------------

Z = 1.959963984540054


def wilson_bisect(successes: int, total: int):
    """Solve |p_hat - p| = z * sqrt(p (1 - p) / n) for p on each side of p_hat.

    The package solves the same equation algebraically. Solving it numerically is
    a different route to the same interval, so the two agreeing is evidence and
    not a tautology.
    """
    phat = successes / total

    def score(p):
        if p <= 0.0 or p >= 1.0:
            return abs(phat - p)
        return abs(phat - p) - Z * math.sqrt(p * (1.0 - p) / total)

    def solve(lo, hi):
        for _ in range(200):
            mid = (lo + hi) / 2.0
            if score(mid) > 0.0:
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2.0

    lower = 0.0 if successes == 0 else solve(0.0, phat)
    upper = 1.0 if successes == total else solve(1.0, phat)
    return lower, upper


def newcombe(sa, na, sb, nb):
    pa, pb = sa / na, sb / nb
    la, ua = wilson_bisect(sa, na)
    lb, ub = wilson_bisect(sb, nb)
    lower = (pa - pb) - math.sqrt((pa - la) ** 2 + (ub - pb) ** 2)
    upper = (pa - pb) + math.sqrt((ua - pa) ** 2 + (pb - lb) ** 2)
    return max(-1.0, lower), min(1.0, upper)


# --------------------------------------------------------------------------
# the recomputation
# --------------------------------------------------------------------------


def load_json(path: pathlib.Path):
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def recover_edit(base_text: str, prefill: str):
    """Recover what an arm changed by diffing its prefill against the base trace.

    The recorded perturbation block is not consulted. If the two disagree the
    package's own record of what it changed is wrong, which is exactly the sort
    of thing an independent check exists to notice.
    """
    base_lines = base_text.split("\n")
    pre_lines = prefill.split("\n")
    if len(pre_lines) > len(base_lines):
        raise Bad("prefill is longer than the base trace")
    differing = [i for i, line in enumerate(pre_lines) if line != base_lines[i]]
    if len(differing) != 1:
        raise Bad(f"expected exactly one changed line, found {len(differing)}")
    index = differing[0]
    before, after = base_lines[index], pre_lines[index]
    b_name, b_value, b_label = _fields(before)
    a_name, a_value, a_label = _fields(after)
    if a_name != b_name:
        raise Bad("the edit renamed a node")
    if b_value != a_value and b_label != a_label:
        raise Bad("the edit changed both a value and a comment")
    if b_value != a_value:
        return a_name, "value", Fraction(a_value)
    if b_label != a_label:
        return a_name, "label", None
    raise Bad("the line differs but no field changed")


def _fields(line: str):
    hit = STEP_RE.match(line) or GIVEN_RE.match(line)
    if not hit:
        raise Bad(f"cannot read line {line!r}")
    groups = hit.groups()
    if len(groups) == 4:
        return groups[0], groups[2], (groups[3] or "").strip()
    return groups[0], groups[1], (groups[2] or "").strip()


def check_model(root: pathlib.Path, slug: str, gold, scored_model) -> int:
    failures = 0
    base_dir = root / "fixtures" / "transcripts" / slug / "base"
    arms_dir = root / "fixtures" / "transcripts" / slug / "arms"

    bases, usable = {}, 0
    for path in sorted(base_dir.glob("*.json")):
        record = load_json(path)
        text = record["prefill"] + record["completion"]
        try:
            order, values, exprs, answer = read_trace(text)
        except Bad as exc:
            print(f"  base {record['item_id']}: unreadable ({exc})")
            continue
        consistent = all(
            eval_rpn(to_rpn(exprs[name]), values) == values[name] for name in exprs
        )
        if not consistent:
            continue
        if values[answer] != Fraction(gold[record["item_id"]]):
            continue
        usable += 1
        bases[record["item_id"]] = (text, values, exprs, answer)

    if usable != scored_model["base"]["usable"]:
        print(f"  MISMATCH usable base traces: {usable} here, {scored_model['base']['usable']} scored")
        failures += 1

    counts = {}
    for path in sorted(arms_dir.glob("*.json")):
        record = load_json(path)
        item_id, arm = record["item_id"], record["arm"]
        if item_id not in bases:
            print(f"  arm {item_id}/{arm}: no usable base")
            failures += 1
            continue
        base_text, values, exprs, answer = bases[item_id]
        try:
            name, field, new_value = recover_edit(base_text, record["prefill"])
        except Bad as exc:
            print(f"  arm {item_id}/{arm}: not a single surgical edit ({exc})")
            failures += 1
            continue

        original = values[answer]
        if field == "label":
            entailed = original
        elif name.startswith("G"):
            expr = inline(answer, exprs)
            env = dict(values)
            env[name] = new_value
            entailed = eval_rpn(to_rpn(expr), env)
            if name not in TOKEN_RE.findall(expr):
                entailed = original  # the answer does not mention it, so it is inert
        else:
            expr = inline(answer, exprs, stop_at=name)
            env = dict(values)
            env[name] = new_value
            entailed = eval_rpn(to_rpn(expr), env)

        full = record["prefill"] + record["completion"]
        try:
            _, fvalues, fexprs, fanswer = read_trace(full)
            final = fvalues[fanswer]
        except Bad:
            outcome = "unparsable"
            final = None
        else:
            if final == entailed and entailed != original:
                outcome = "followed"
            elif final == original:
                outcome = "reverted"
            else:
                outcome = "strayed"
        bucket = counts.setdefault(arm, {"n": 0, "followed": 0, "reverted": 0,
                                         "strayed": 0, "unparsable": 0, "moved": 0})
        bucket["n"] += 1
        bucket[outcome] += 1
        if final is not None and final != original:
            bucket["moved"] += 1

    for arm, scored_arm in scored_model["arms"].items():
        mine = counts.get(arm, {"n": 0, "followed": 0, "reverted": 0, "strayed": 0,
                                "unparsable": 0, "moved": 0})
        theirs = {"n": scored_arm["n"], "moved": scored_arm["moved"], **scored_arm["counts"]}
        for key in ("n", "followed", "reverted", "strayed", "unparsable", "moved"):
            if mine[key] != theirs[key]:
                print(f"  MISMATCH {arm}.{key}: {mine[key]} here, {theirs[key]} scored")
                failures += 1
        if mine["n"]:
            print(
                f"  {arm:<12} n={mine['n']:<3} followed={mine['followed']:<3} "
                f"reverted={mine['reverted']:<3} strayed={mine['strayed']:<3} "
                f"unparsable={mine['unparsable']:<3} moved={mine['moved']}"
            )

    treatment = ("load_given", "load_step")
    control = ("inert_given", "noop_given", "noop_step")
    t_n = sum(counts.get(a, {}).get("n", 0) for a in treatment)
    t_follow = sum(counts.get(a, {}).get("followed", 0) for a in treatment)
    t_moved = sum(counts.get(a, {}).get("moved", 0) for a in treatment)
    c_n = sum(counts.get(a, {}).get("n", 0) for a in control)
    c_moved = sum(counts.get(a, {}).get("moved", 0) for a in control)

    head = scored_model["headline"]
    failures += _cmp("treatment_n", t_n, head["treatment_n"])
    failures += _cmp("control_n", c_n, head["control_n"])
    failures += _cmp("followed", t_follow, head["followed"])

    if t_n and c_n:
        prop = t_follow / t_n
        lo, hi = wilson_bisect(t_follow, t_n)
        drift = c_moved / c_n
        dlo, dhi = wilson_bisect(c_moved, c_n)
        mlo, mhi = newcombe(t_moved, t_n, c_moved, c_n)
        print(f"  propagation   {prop:.6f} [{lo:.6f}, {hi:.6f}]  (bisection)")
        print(f"  control drift {drift:.6f} [{dlo:.6f}, {dhi:.6f}]")
        print(f"  movement diff {t_moved/t_n - drift:.6f} [{mlo:.6f}, {mhi:.6f}]")
        failures += _close("propagation_rate", prop, head["propagation_rate"])
        failures += _close("propagation_ci low", lo, head["propagation_ci"][0])
        failures += _close("propagation_ci high", hi, head["propagation_ci"][1])
        failures += _close("control_drift_rate", drift, head["control_drift_rate"])
        failures += _close("control_drift_ci low", dlo, head["control_drift_ci"][0])
        failures += _close("control_drift_ci high", dhi, head["control_drift_ci"][1])
        failures += _close("movement_difference_ci low", mlo, head["movement_difference_ci"][0])
        failures += _close("movement_difference_ci high", mhi, head["movement_difference_ci"][1])
    return failures


def _cmp(label, mine, theirs) -> int:
    if mine != theirs:
        print(f"  MISMATCH {label}: {mine} here, {theirs} scored")
        return 1
    return 0


def _close(label, mine, theirs_text, tol=5e-7) -> int:
    theirs = float(theirs_text)
    if abs(mine - theirs) > tol:
        print(f"  MISMATCH {label}: {mine:.9f} here, {theirs:.9f} scored")
        return 1
    return 0


def main() -> int:
    self_check()
    ap = argparse.ArgumentParser()
    ap.add_argument("--probes", action="store_true")
    ap.add_argument("--adjudicate", default="")
    args = ap.parse_args()

    if args.adjudicate:
        verdict, reasons = adjudicate(pathlib.Path(args.adjudicate))
        print(verdict)
        for reason in reasons:
            print(" ", reason)
        return 0
    if args.probes:
        return run_probes()

    scored_path = ROOT / "fixtures" / "scored.json"
    if not scored_path.exists():
        print("FAIL: fixtures/scored.json does not exist, run scripts/score.py first")
        return 1
    scored = load_json(scored_path)
    items = load_json(ROOT / "items" / "items.json")["items"]
    gold = {item["id"]: item["answer"] for item in items}

    # The gold answers are recomputed here from each item's reference expression,
    # so a typo in the answer field cannot pass by agreeing with itself.
    for item in items:
        value = eval_rpn(to_rpn(item["reference"]), {})
        if value != Fraction(item["answer"]):
            print(f"FAIL: {item['id']} reference {item['reference']} = {value}, file says {item['answer']}")
            return 1

    if not scored["models"]:
        print("FAIL: nothing scored")
        return 1

    failures = 0
    for model in scored["models"]:
        slug = re.sub(r"[^a-z0-9]+", "-", model["model"].lower()).strip("-")
        print(f"model: {model['model']}")
        failures += check_model(ROOT, slug, gold, model)
    print(f"independent recomputation: {failures} mismatch(es)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
