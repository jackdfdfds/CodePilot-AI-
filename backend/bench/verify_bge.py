"""Check the exported runtime against the original Torch embeddings."""

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from codepilot.vectors import BGE, model_path  # noqa: E402

folder = model_path()
reference = json.loads((folder / "reference.json").read_text(encoding="utf8"))
encoder = BGE(folder)
expected = np.array(reference["expected"])
actual = np.array(encoder.encode(reference["texts"]))
np.testing.assert_allclose(actual, expected, atol=1e-5, rtol=1e-4)
np.testing.assert_allclose(encoder.encode(reference["texts"][:1]), expected[:1], atol=1e-5, rtol=1e-4)
print(encoder.version)
print(
    "shape",
    actual.shape,
    "max_abs_error",
    np.abs(actual - expected).max(),
    "min_cosine",
    (actual * expected).sum(axis=1).min(),
)
