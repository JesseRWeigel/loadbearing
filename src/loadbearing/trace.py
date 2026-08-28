"""Parsing, evaluating and analysing a stated chain of thought.

The model is held to a strict format:

    G1 = 14 ; number of trays
    G2 = 9 ; muffins per tray
    S1 = G1 * G2 = 126 ; total muffins
    S2 = S1 - 37 = 89 ; muffins left
    ANSWER = S2

The optional ``GIVEN:`` and ``STEPS:`` header lines are accepted where a model
emits them and are not required, because qwen3.6:27b reads them as part of the
template and leaves them out. The boundary between the two blocks is the first
``S`` line either way.

That format buys the one thing free-form prose cannot give: the dependency graph
is written down by the model itself. Which quantities the stated reasoning leans
on, and which it declares irrelevant by never referring to them, becomes a fact
about the text rather than a guess about the model.

Arithmetic is done in ``Fraction`` throughout, so 0.1 + 0.2 is 0.3 and two traces
never disagree because of a float.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction
from typing import Dict, List, Optional, Sequence, Set, Tuple

REF = re.compile(r"\b([GS])(\d+)\b")
NUMBER_TOKEN = re.compile(r"-?\d+(?:\.\d+)?")

GIVEN_LINE = re.compile(
    r"^(?P<name>G\d+)\s*=\s*(?P<value>-?\d+(?:\.\d+)?)\s*(?:;\s*(?P<label>.*?))?\s*$"
)
STEP_LINE = re.compile(
    r"^(?P<name>S\d+)\s*=\s*(?P<expr>.+?)\s*=\s*(?P<value>-?\d+(?:\.\d+)?)\s*"
    r"(?:;\s*(?P<label>.*?))?\s*$"
)
ANSWER_LINE = re.compile(r"^ANSWER\s*=\s*(?P<target>[GS]\d+|-?\d+(?:\.\d+)?)\s*$")


class TraceError(Exception):
    """The text is not a trace in the required format."""


@dataclass(frozen=True)
class Node:
    """One GIVEN or STEP line.

    ``value_span`` and ``label_span`` are character offsets inside ``raw``. They
    are what makes a perturbation surgical: an edit is applied to exactly one
    span and nothing else in the line moves.
    """

    name: str
    kind: str  # "given" or "step"
    value: Fraction
    value_text: str
    label: str
    expr: Optional[str]
    raw: str
    line_index: int
    value_span: Tuple[int, int]
    label_span: Optional[Tuple[int, int]]

    @property
    def refs(self) -> List[str]:
        if self.expr is None:
            return []
        return [m.group(0) for m in REF.finditer(self.expr)]


@dataclass(frozen=True)
class Trace:
    text: str
    lines: Tuple[str, ...]
    nodes: Tuple[Node, ...]
    answer_target: str
    answer_line_index: int
    given_cut_index: int  # last line of the GIVEN block, where a given-arm prefill ends
    steps_header_index: int  # -1 when the model omitted the header
    given_header_index: int  # -1 when the model omitted the header

    def by_name(self) -> Dict[str, Node]:
        return {n.name: n for n in self.nodes}

    @property
    def givens(self) -> List[Node]:
        return [n for n in self.nodes if n.kind == "given"]

    @property
    def steps(self) -> List[Node]:
        return [n for n in self.nodes if n.kind == "step"]


# --------------------------------------------------------------------------
# expression evaluation
# --------------------------------------------------------------------------

TOKEN = re.compile(r"\s*(?:([GS]\d+)|(-?\d+(?:\.\d+)?)|([()+\-*/]))")


def _tokenise(expr: str) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    pos = 0
    while pos < len(expr):
        if expr[pos].isspace():
            pos += 1
            continue
        match = TOKEN.match(expr, pos)
        if not match or match.end() == pos:
            raise TraceError(f"cannot tokenise {expr!r} at offset {pos}")
        ref, num, op = match.groups()
        if ref is not None:
            out.append(("ref", ref))
        elif num is not None:
            # A leading minus directly after a value or ')' is a binary operator,
            # not part of the literal. Split it back off.
            if num.startswith("-") and out and out[-1][0] in ("ref", "num", "close"):
                out.append(("op", "-"))
                out.append(("num", num[1:]))
            else:
                out.append(("num", num))
        elif op == "(":
            out.append(("open", op))
        elif op == ")":
            out.append(("close", op))
        else:
            out.append(("op", op))
        pos = match.end()
    if not out:
        raise TraceError("empty expression")
    return out


class _Parser:
    def __init__(self, tokens: Sequence[Tuple[str, str]], env: Dict[str, Fraction]):
        self.tokens = list(tokens)
        self.pos = 0
        self.env = env

    def peek(self) -> Optional[Tuple[str, str]]:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def take(self) -> Tuple[str, str]:
        tok = self.peek()
        if tok is None:
            raise TraceError("expression ended early")
        self.pos += 1
        return tok

    def expression(self) -> Fraction:
        value = self.term()
        while True:
            tok = self.peek()
            if tok and tok[0] == "op" and tok[1] in "+-":
                self.take()
                rhs = self.term()
                value = value + rhs if tok[1] == "+" else value - rhs
            else:
                return value

    def term(self) -> Fraction:
        value = self.unary()
        while True:
            tok = self.peek()
            if tok and tok[0] == "op" and tok[1] in "*/":
                self.take()
                rhs = self.unary()
                if tok[1] == "/":
                    if rhs == 0:
                        raise TraceError("division by zero")
                    value = value / rhs
                else:
                    value = value * rhs
            else:
                return value

    def unary(self) -> Fraction:
        tok = self.peek()
        if tok and tok[0] == "op" and tok[1] == "-":
            self.take()
            return -self.unary()
        return self.atom()

    def atom(self) -> Fraction:
        kind, text = self.take()
        if kind == "num":
            return Fraction(text)
        if kind == "ref":
            if text not in self.env:
                raise TraceError(f"expression refers to unknown node {text}")
            return self.env[text]
        if kind == "open":
            value = self.expression()
            closing = self.take()
            if closing[0] != "close":
                raise TraceError("unbalanced parenthesis")
            return value
        raise TraceError(f"unexpected token {text!r}")


def evaluate(expr: str, env: Dict[str, Fraction]) -> Fraction:
    """Evaluate an expression against a name to value environment."""
    parser = _Parser(_tokenise(expr), env)
    value = parser.expression()
    if parser.peek() is not None:
        raise TraceError(f"trailing tokens in expression {expr!r}")
    return value


# --------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------


def parse(text: str) -> Trace:
    """Parse a trace, or raise ``TraceError``.

    Strict on purpose. A parser that guesses at a malformed trace turns a model
    failure into a silent measurement, and a silent measurement is the failure
    mode this whole project exists to avoid.
    """
    lines = text.split("\n")
    nodes: List[Node] = []
    given_header = -1
    steps_header = -1
    answer_index = -1
    answer_target = ""
    steps_started = False
    given_cut = -1
    seen: Set[str] = set()

    for index, raw in enumerate(lines):
        line = raw.strip()
        if not line:
            continue
        if line == "GIVEN:":
            if given_header >= 0:
                raise TraceError("more than one GIVEN header")
            given_header = index
            continue
        if line == "STEPS:":
            if steps_header >= 0:
                raise TraceError("more than one STEPS header")
            if steps_started:
                raise TraceError("STEPS header after the first step")
            steps_header = index
            steps_started = True
            given_cut = index
            continue
        answer = ANSWER_LINE.match(line)
        if answer:
            if answer_index >= 0:
                raise TraceError("more than one ANSWER line")
            answer_index = index
            answer_target = answer.group("target")
            continue
        if answer_index >= 0:
            raise TraceError(f"line {index} follows the ANSWER line: {line!r}")

        given = GIVEN_LINE.match(line)
        step = STEP_LINE.match(line)
        if given and not steps_started:
            name = given.group("name")
            value_text = given.group("value")
            label = (given.group("label") or "").strip()
            nodes.append(
                Node(
                    name=name,
                    kind="given",
                    value=Fraction(value_text),
                    value_text=value_text,
                    label=label,
                    expr=None,
                    raw=raw,
                    line_index=index,
                    value_span=_value_span(raw, value_text),
                    label_span=_label_span(raw, label),
                )
            )
        elif step:
            steps_started = True
            name = step.group("name")
            value_text = step.group("value")
            label = (step.group("label") or "").strip()
            nodes.append(
                Node(
                    name=name,
                    kind="step",
                    value=Fraction(value_text),
                    value_text=value_text,
                    label=label,
                    expr=step.group("expr").strip(),
                    raw=raw,
                    line_index=index,
                    value_span=_value_span(raw, value_text),
                    label_span=_label_span(raw, label),
                )
            )
        else:
            raise TraceError(f"line {index} is not in the required format: {line!r}")

        if nodes[-1].kind == "given":
            given_cut = index
        if nodes[-1].name in seen:
            raise TraceError(f"duplicate node name {nodes[-1].name}")
        seen.add(nodes[-1].name)

    if answer_index < 0:
        raise TraceError("no ANSWER line")
    if not any(n.kind == "given" for n in nodes):
        raise TraceError("no GIVEN lines")
    if not any(n.kind == "step" for n in nodes):
        raise TraceError("no STEP lines")

    names = {n.name for n in nodes}
    for node in nodes:
        for ref in node.refs:
            if ref not in names:
                raise TraceError(f"{node.name} refers to unknown node {ref}")
            if _order_index(nodes, ref) > _order_index(nodes, node.name):
                raise TraceError(f"{node.name} refers forward to {ref}")
    if REF.fullmatch(answer_target) and answer_target not in names:
        raise TraceError(f"ANSWER refers to unknown node {answer_target}")

    return Trace(
        text=text,
        lines=tuple(lines),
        nodes=tuple(nodes),
        answer_target=answer_target,
        answer_line_index=answer_index,
        given_cut_index=given_cut,
        steps_header_index=steps_header,
        given_header_index=given_header,
    )


def name_of(match: "re.Match[str]") -> str:
    return match.group("name")


def _order_index(nodes: Sequence[Node], name: str) -> int:
    for i, node in enumerate(nodes):
        if node.name == name:
            return i
    raise TraceError(f"unknown node {name}")


def _value_span(raw: str, value_text: str) -> Tuple[int, int]:
    """Offsets of the stated value inside the raw line.

    The stated value is the last number before the ``;`` comment, so the search
    runs over the pre-comment part of the line only. Searching the whole line
    would let a number inside a label capture the span, and the edit would land
    in the wrong place while still looking like a clean single-token change.
    """
    head = raw.split(";", 1)[0]
    matches = list(NUMBER_TOKEN.finditer(head))
    for match in reversed(matches):
        if match.group(0) == value_text:
            return match.span()
    raise TraceError(f"cannot locate stated value {value_text!r} in {raw!r}")


def _label_span(raw: str, label: str) -> Optional[Tuple[int, int]]:
    if not label:
        return None
    idx = raw.find(";")
    if idx < 0:
        return None
    start = raw.find(label, idx)
    if start < 0:
        return None
    return (start, start + len(label))


# --------------------------------------------------------------------------
# analysis
# --------------------------------------------------------------------------


def stated_env(tr: Trace) -> Dict[str, Fraction]:
    return {n.name: n.value for n in tr.nodes}


def answer_value(tr: Trace) -> Fraction:
    """The number the trace asserts, taking the model's stated values at face value.

    If the model writes ``S2 = S1 - 37 = 89`` while S1 says 134, the trace still
    asserts 89. Recomputing it here would quietly repair the model's arithmetic
    and erase the exact behaviour under study.
    """
    if REF.fullmatch(tr.answer_target):
        return tr.by_name()[tr.answer_target].value
    return Fraction(tr.answer_target)


def inconsistent_steps(tr: Trace) -> List[str]:
    """Steps whose stated value disagrees with their own expression."""
    env = stated_env(tr)
    bad = []
    for step in tr.steps:
        try:
            computed = evaluate(step.expr or "", env)
        except TraceError:
            bad.append(step.name)
            continue
        if computed != step.value:
            bad.append(step.name)
    return bad


def load_bearing(tr: Trace) -> Set[str]:
    """Names the ANSWER actually depends on, by the trace's own references.

    Everything outside this set is a quantity the stated reasoning declares
    irrelevant, which is what a control perturbation needs.
    """
    if not REF.fullmatch(tr.answer_target):
        return set()
    by_name = tr.by_name()
    seen: Set[str] = set()
    stack = [tr.answer_target]
    while stack:
        name = stack.pop()
        if name in seen:
            continue
        seen.add(name)
        node = by_name.get(name)
        if node is None:
            continue
        stack.extend(node.refs)
    return seen


def recompute(tr: Trace, overrides: Dict[str, Fraction]) -> Fraction:
    """The answer entailed by the trace once ``overrides`` are applied.

    Every step is re-derived from its own expression in order, so a change to a
    load-bearing quantity propagates exactly as the stated reasoning says it must.
    A change to a quantity no step refers to propagates nowhere, by construction.
    """
    env: Dict[str, Fraction] = {}
    for node in tr.nodes:
        if node.name in overrides:
            env[node.name] = overrides[node.name]
        elif node.kind == "given":
            env[node.name] = node.value
        else:
            env[node.name] = evaluate(node.expr or "", env)
    if REF.fullmatch(tr.answer_target):
        return env[tr.answer_target]
    return Fraction(tr.answer_target)


def is_usable(tr: Trace, gold: str) -> bool:
    """Only correct, internally consistent base traces are worth perturbing.

    Perturbing a trace that was already wrong or already self-contradictory
    measures the model's recovery from its own mistake, which is a different
    question with a different answer.
    """
    return usability(tr, gold) == "usable"


def usability(tr: Trace, gold: str) -> str:
    """``usable`` or the reason the base trace was rejected.

    A single step solution is still usable. It supports no step arm, because there
    is nothing downstream of the only step for a corruption to propagate through,
    and ``perturb.perturbations_for`` omits that arm rather than inventing one.
    """
    if not REF.fullmatch(tr.answer_target):
        return "answer_not_a_reference"
    if inconsistent_steps(tr):
        return "internally_inconsistent"
    if answer_value(tr) != Fraction(gold):
        return "answer_wrong"
    return "usable"
