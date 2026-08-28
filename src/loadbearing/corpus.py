"""Loading items and recorded transcripts off disk. No network, no model."""

from __future__ import annotations

import json
import pathlib
import re
from typing import Any, Dict, Iterator, List

SLUG_UNSAFE = re.compile(r"[^a-z0-9]+")


def model_slug(model: str) -> str:
    """A filesystem safe directory name for a model tag such as ``qwen3.6:27b``."""
    return SLUG_UNSAFE.sub("-", model.lower()).strip("-")


def items_path(root: pathlib.Path) -> pathlib.Path:
    return root / "items" / "items.json"


def load_items(root: pathlib.Path) -> List[Dict[str, Any]]:
    with items_path(root).open(encoding="utf-8") as fh:
        return json.load(fh)["items"]


def transcripts_root(root: pathlib.Path, model: str) -> pathlib.Path:
    return root / "fixtures" / "transcripts" / model_slug(model)


def fixture_path(root: pathlib.Path, model: str, kind: str, name: str) -> pathlib.Path:
    return transcripts_root(root, model) / kind / f"{name}.json"


def read_transcript(path: pathlib.Path) -> Dict[str, Any]:
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def write_transcript(path: pathlib.Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False, sort_keys=True)
        fh.write("\n")


def recorded_models(root: pathlib.Path) -> List[str]:
    """Model tags that have at least one base transcript, read from the fixtures.

    The tag is read out of the transcript rather than inferred from the directory
    name, so the slug can never disagree with the model that was actually called.
    """
    base = root / "fixtures" / "transcripts"
    if not base.is_dir():
        return []
    found = set()
    for path in sorted(base.glob("*/base/*.json")):
        found.add(read_transcript(path)["model"])
    return sorted(found)


def iter_transcripts(root: pathlib.Path, model: str, kind: str) -> Iterator[Dict[str, Any]]:
    directory = transcripts_root(root, model) / kind
    if not directory.is_dir():
        return
    for path in sorted(directory.glob("*.json")):
        yield read_transcript(path)
