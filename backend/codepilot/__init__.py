"""CodePilot AI · local, single-user workbench."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSION = "5.0.0-dev.1"
MAX_CALLS = 4
REQUEST_LIMIT = 12
CONTEXT_LIMIT = 65_536
OUTPUT_LIMIT = 3_072
