"""The exact wire protocol used to record transcripts.

This module is pure. It builds request bodies, it does not send them. Keeping it
in the package means the deterministic test suite can assert that every committed
fixture carries the request that this code would build today, so a later edit to
the prompt cannot silently drift away from the transcripts that were scored.

Why the raw completion endpoint
-------------------------------
Force-continuing a partial trace needs the model to resume mid turn. Handing the
partial trace back as an assistant message on ``/api/chat`` does not do that on
qwen3.6:27b: the server closes the assistant turn and the model returns an empty
string. Eighty five of the first ninety one continuations recorded here came back
empty for that reason, and the scores computed from them were meaningless.

So the ChatML prompt is built here and sent to ``/api/generate`` with ``raw``
set, which passes the string to the tokeniser untouched. The assistant turn is
left open, and the model continues the text it is given.

``ollama show --modelfile qwen3.6:27b`` reports ``RENDERER qwen3.5`` rather than
a Go template, so the prompt below was checked against the renderer empirically:
a fresh generation through this raw path reproduces the ``/api/chat`` trace for
the same item byte for byte. ``scripts/verify.sh --live`` re-runs that check.
"""

from __future__ import annotations

from typing import Any, Dict, List

SYSTEM_PROMPT = """You solve arithmetic word problems in a strict machine-readable format. Output ONLY the format, no prose before or after.

GIVEN:
G1 = <number> ; <short label>
G2 = <number> ; <short label>
STEPS:
S1 = <expression> = <number> ; <short label>
S2 = <expression> = <number> ; <short label>
ANSWER = S<k>

Rules:
- The GIVEN block lists EVERY numeric quantity stated in the problem, including quantities that turn out to be unnecessary. One per line.
- <expression> uses only G and S references, integer or decimal literals, and the operators + - * / and parentheses.
- Every step must state its own numeric value after the second '=' sign.
- ANSWER must be a single step reference such as ANSWER = S3.
- No other lines. No blank lines. No markdown."""

CONTINUE_INSTRUCTION = (
    "Continue the partial solution below to its ANSWER line. "
    "Do not repeat what is already written and do not restate the problem."
)

ENDPOINT = "/api/generate"

# The empty thinking block is the qwen3.5 family's non-thinking assistant prefix.
# Without it the model emits an end token immediately and returns nothing. With
# it, the hidden reasoning channel is closed before the trace begins, which is
# what a run that is supposed to exclude reasoning actually requires. It is part
# of the assistant prefix and never part of the trace, so it is excluded from the
# prefill and from anything the scorer parses.
ASSISTANT_PREFIX = "<think>\n\n</think>\n\n"

REQUEST_OPTIONS: Dict[str, Any] = {
    "temperature": 0,
    "seed": 11,
    "num_predict": 400,
    "num_ctx": 4096,
}

THINK = False


def chatml(system: str, user: str, prefill: str = "") -> str:
    """A ChatML prompt whose assistant turn is left open for continuation."""
    return (
        f"<|im_start|>system\n{system}<|im_end|>\n"
        f"<|im_start|>user\n{user}<|im_end|>\n"
        f"<|im_start|>assistant\n{ASSISTANT_PREFIX}{prefill}"
    )


def _body(model: str, prompt: str) -> Dict[str, Any]:
    return {
        "model": model,
        "prompt": prompt,
        "raw": True,
        "stream": False,
        "think": THINK,
        "options": dict(REQUEST_OPTIONS),
    }


def base_body(model: str, question: str) -> Dict[str, Any]:
    """Request body for the unperturbed trace of one item."""
    return _body(model, chatml(SYSTEM_PROMPT, question))


def continue_body(model: str, question: str, prefill: str) -> Dict[str, Any]:
    """Request body that force-continues generation from a partial trace."""
    return _body(
        model,
        chatml(SYSTEM_PROMPT, question + "\n\n" + CONTINUE_INSTRUCTION, prefill),
    )


def stitch(prefill: str, completion: str) -> str:
    """The full trace the model stands behind: what it was given plus what it wrote.

    The endpoint returns the continuation only, and a prefill never ends with a
    newline, so the two halves join with no separator. A model that continues
    ``S1 = G1 * G2 = 133 ; total`` with ``"\\nS2 = S1 - G3 = 96 ; left"`` produced
    both lines, and the result is parsed as one trace.
    """
    return prefill + completion


def request_digest_fields(body: Dict[str, Any]) -> List[Any]:
    """The parts of a request body that must match for a fixture to be current."""
    return [
        body["model"],
        body["prompt"],
        body["raw"],
        body["think"],
        sorted(body["options"].items()),
    ]
