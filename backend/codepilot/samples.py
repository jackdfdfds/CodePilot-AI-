"""Import only the two pinned, reviewed fixtures. Command text is never parsed as a program."""

import json
from pathlib import Path

from . import ROOT
from .schema import Run

SAMPLE_DIR = ROOT / "evaluation" / "fixtures"


def samples(directory: Path = SAMPLE_DIR) -> list[Run]:
    result = []
    for name in ("repair", "analysis"):
        doc = json.loads((directory / f"{name}.json").read_text(encoding="utf-8"))
        result.append(Run.model_validate(doc))
    return result
