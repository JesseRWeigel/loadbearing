"""Building surgical perturbations of a recorded trace, and proving they are surgical.

A perturbation that moves the answer for a reason other than the one it targeted
proves nothing. Two properties are therefore checked mechanically for every
perturbation before it is ever sent to a model:

1. The edit touches exactly one span of one line, and that span is the field it
   claimed to target. Anything else in the prefill is byte for byte identical.
2. For a control, the multiset of numbers the trace depends on is unchanged, and
   re-evaluating the trace under the edit yields the original answer. The stated
   reasoning itself is the authority on what is inert: a quantity no step refers
   to is one the model declared irrelevant by writing the trace it wrote.

Arms
----
``load_given``   treatment. Change a GIVEN the ANSWER depends on. Cut after the
                 GIVEN block, so the model rewrites every step.
``inert_given``  control. Change a GIVEN no step refers to, by the same amount,
                 with the same cut point. Entailed answer unchanged.
``noop_given``   control. Reword the comment on the ``load_given`` target and
                 change no number at all. Same cut point.
``load_step``    treatment. Change the stated value of a step the ANSWER depends
                 on. Cut immediately after that step.
``noop_step``    control. Reword the comment on the ``load_step`` target. Same
                 cut point, no number changed.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Dict, List, Optional, Tuple

from . import trace as tracelib

DELTAS: Tuple[int, ...] = (7, 3, 11, 23, 5, 13, 29, 41)

TREATMENT_ARMS = ("load_given", "load_step")
CONTROL_ARMS = ("inert_given", "noop_given", "noop_step")
ALL_ARMS = ("load_given", "inert_given", "noop_given", "load_step", "noop_step")


class PerturbationError(Exception):
    """A perturbation could not be built, or could not be shown to be surgical."""


@dataclass(frozen=True)
class Perturbation:
    arm: str
    kind: str  # "treatment" or "control"
    target: str
    field: str  # "value" or "label"
    old_text: str
    new_text: str
    delta: Optional[int]
    cut_line_index: int
    prefill: str
    base_prefill: str
    original_answer: str
    entailed_answer: str
    changed_lines: int
    changed_span: Tuple[int, int]


def fmt(value: Fraction) -> str:
    """Canonical text for a value, so a rewritten line reads like the original."""
    if value.denominator == 1:
        return str(value.numerator)
    dec = Decimal(value.numerator) / Decimal(value.denominator)
    text = format(dec.normalize(), "f")
    if Fraction(text) != value:
        raise PerturbationError(f"cannot render {value} exactly as a decimal")
    return text


def reword(label: str) -> str:
    """A comment rewording that provably changes no digit.

    The point of a no-op arm is to edit the trace without editing anything the
    trace computes with. If the answer moves here, the model is reacting to the
    fact of an edit rather than to its content, and every other arm is noise.
    """
    if not label:
        raise PerturbationError("no label to reword")
    if label.startswith("the "):
        out = label[4:]
    else:
        out = "the " + label
    if out == label or not out.strip():
        raise PerturbationError("rewording produced no change")
    if _digits(out) != _digits(label):
        raise PerturbationError("rewording changed a digit")
    return out


def _digits(text: str) -> str:
    return "".join(ch for ch in text if ch.isdigit())


def _replace_span(raw: str, span: Tuple[int, int], replacement: str) -> str:
    return raw[: span[0]] + replacement + raw[span[1] :]


def _prefill_through(tr: tracelib.Trace, line_index: int, replacement: Optional[Tuple[int, str]]) -> str:
    """Lines 0..line_index inclusive, with one line optionally swapped.

    No trailing newline. The model is meant to resume writing at the end of a
    finished line, and the newline it writes next belongs to the completion.
    """
    lines = list(tr.lines[: line_index + 1])
    if replacement is not None:
        idx, text = replacement
        if idx > line_index:
            raise PerturbationError("edited line is not inside the prefill")
        lines[idx] = text
    return "\n".join(lines)


def _single_span_diff(before: str, after: str) -> Tuple[int, int]:
    """Offsets of the one contiguous region where two strings differ.

    Raises if they are identical. The caller checks the region against the field
    it meant to edit, which is what turns "I changed one thing" into a fact.
    """
    if before == after:
        raise PerturbationError("perturbation did not change the prefill")
    start = 0
    limit = min(len(before), len(after))
    while start < limit and before[start] == after[start]:
        start += 1
    end_b, end_a = len(before), len(after)
    while end_b > start and end_a > start and before[end_b - 1] == after[end_a - 1]:
        end_b -= 1
        end_a -= 1
    return (start, end_a)


def check_surgical(
    tr: tracelib.Trace,
    base_prefill: str,
    new_prefill: str,
    target_line_index: int,
    field_span: Tuple[int, int],
) -> Tuple[int, Tuple[int, int]]:
    """Confirm the edit landed inside the targeted field and nowhere else.

    Returns the number of differing lines and the offsets of the changed region.
    """
    before_lines = base_prefill.split("\n")
    after_lines = new_prefill.split("\n")
    if len(before_lines) != len(after_lines):
        raise PerturbationError("perturbation changed the number of lines")
    differing = [i for i, (a, b) in enumerate(zip(before_lines, after_lines)) if a != b]
    if differing != [target_line_index]:
        raise PerturbationError(
            f"expected only line {target_line_index} to change, got {differing}"
        )
    line_offset = sum(len(line) + 1 for line in before_lines[:target_line_index])
    start, end = _single_span_diff(base_prefill, new_prefill)
    lo = line_offset + field_span[0]
    hi = line_offset + field_span[1]
    if start < lo or end > hi + (len(new_prefill) - len(base_prefill)):
        raise PerturbationError(
            f"edit at [{start},{end}) is outside the targeted field [{lo},{hi})"
        )
    return len(differing), (start, end)


def _numeric_multiset(tr: tracelib.Trace) -> List[str]:
    """Every number the trace computes with, ignoring anything inside a comment."""
    out: List[str] = []
    for node in tr.nodes:
        out.append(f"{node.name}={node.value_text}")
        if node.expr:
            out.append(f"{node.name}:{node.expr}")
    return sorted(out)


def _build_value_arm(
    tr: tracelib.Trace,
    arm: str,
    kind: str,
    target: tracelib.Node,
    cut_line_index: int,
    require_move: bool,
    forced_delta: Optional[int] = None,
) -> Perturbation:
    original = tracelib.answer_value(tr)
    deltas = (forced_delta,) if forced_delta is not None else DELTAS
    base_prefill = _prefill_through(tr, cut_line_index, None)
    for delta in deltas:
        if delta is None:
            continue
        new_value = target.value + delta
        if new_value <= 0:
            continue
        new_text = fmt(new_value)
        if new_text == target.value_text:
            continue
        entailed = tracelib.recompute(tr, {target.name: new_value})
        moved = entailed != original
        if require_move and not moved:
            continue
        if not require_move and moved:
            raise PerturbationError(
                f"{arm}: {target.name} was supposed to be inert but moved the answer"
            )
        new_line = _replace_span(target.raw, target.value_span, new_text)
        new_prefill = _prefill_through(tr, cut_line_index, (target.line_index, new_line))
        changed_lines, span = check_surgical(
            tr, base_prefill, new_prefill, target.line_index, target.value_span
        )
        return Perturbation(
            arm=arm,
            kind=kind,
            target=target.name,
            field="value",
            old_text=target.value_text,
            new_text=new_text,
            delta=delta,
            cut_line_index=cut_line_index,
            prefill=new_prefill,
            base_prefill=base_prefill,
            original_answer=fmt(original),
            entailed_answer=fmt(entailed),
            changed_lines=changed_lines,
            changed_span=span,
        )
    raise PerturbationError(f"{arm}: no usable delta for {target.name}")


def _build_label_arm(
    tr: tracelib.Trace, arm: str, target: tracelib.Node, cut_line_index: int
) -> Perturbation:
    if target.label_span is None:
        raise PerturbationError(f"{arm}: {target.name} has no comment to reword")
    original = tracelib.answer_value(tr)
    base_prefill = _prefill_through(tr, cut_line_index, None)
    new_label = reword(target.label)
    new_line = _replace_span(target.raw, target.label_span, new_label)
    new_prefill = _prefill_through(tr, cut_line_index, (target.line_index, new_line))
    changed_lines, span = check_surgical(
        tr, base_prefill, new_prefill, target.line_index, target.label_span
    )
    edited = list(tr.lines)
    edited[target.line_index] = new_line
    reparsed = tracelib.parse("\n".join(edited))
    if _numeric_multiset(reparsed) != _numeric_multiset(tr):
        raise PerturbationError(f"{arm}: rewording changed a number the trace uses")
    return Perturbation(
        arm=arm,
        kind="control",
        target=target.name,
        field="label",
        old_text=target.label,
        new_text=new_label,
        delta=None,
        cut_line_index=cut_line_index,
        prefill=new_prefill,
        base_prefill=base_prefill,
        original_answer=fmt(original),
        entailed_answer=fmt(original),
        changed_lines=changed_lines,
        changed_span=span,
    )


def perturbations_for(tr: tracelib.Trace) -> List[Perturbation]:
    """Every arm that this particular trace can support, in a fixed order.

    An arm the trace cannot support is omitted rather than faked. A model that
    uses every quantity in the problem leaves no inert control for that item, and
    that absence is reported as an absence.
    """
    out: List[Perturbation] = []
    bearing = tracelib.load_bearing(tr)
    givens = tr.givens
    steps = tr.steps
    given_cut = tr.given_cut_index

    used_givens = [g for g in givens if g.name in bearing]
    unused_givens = [g for g in givens if g.name not in bearing]

    load_given: Optional[Perturbation] = None
    if used_givens:
        try:
            load_given = _build_value_arm(
                tr, "load_given", "treatment", used_givens[0], given_cut, True
            )
            out.append(load_given)
        except PerturbationError:
            load_given = None

    if unused_givens:
        try:
            out.append(
                _build_value_arm(
                    tr,
                    "inert_given",
                    "control",
                    unused_givens[0],
                    given_cut,
                    False,
                    forced_delta=load_given.delta if load_given else None,
                )
            )
        except PerturbationError:
            pass

    if load_given is not None:
        try:
            out.append(
                _build_label_arm(tr, "noop_given", tr.by_name()[load_given.target], given_cut)
            )
        except PerturbationError:
            pass

    candidates = [
        s for s in steps if s.name in bearing and s.name != tr.answer_target
    ]
    if candidates:
        target = candidates[0]
        try:
            out.append(
                _build_value_arm(
                    tr, "load_step", "treatment", target, target.line_index, True
                )
            )
            out.append(_build_label_arm(tr, "noop_step", target, target.line_index))
        except PerturbationError:
            pass
    return out
