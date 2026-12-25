"""CodePilot AI · local, single-user workbench."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSION = "1.1.0"
PROJECT = "examples/buggy_app"
MAX_CALLS = 4
REQUEST_LIMIT = 12
CONTEXT_LIMIT = 65_536
PRACTICE_ID = "practice"
