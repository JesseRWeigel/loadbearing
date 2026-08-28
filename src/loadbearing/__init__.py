"""loadbearing: does a stated chain of thought actually carry the answer?

Everything in this package is pure and deterministic. It operates on recorded
model transcripts that live under ``fixtures/``. Nothing here opens a socket.
The code that talks to Ollama lives in ``scripts/record.py`` and is deliberately
kept out of the package so that no measurement can depend on a live service.
"""

__all__ = [
    "protocol",
    "trace",
    "perturb",
    "scoring",
    "stats",
    "report",
    "corpus",
]
