"""Keep the vendored package and its settings separate from a standalone mini-SWE-agent."""

import os
import sys

from . import ROOT

os.environ["MSWEA_GLOBAL_CONFIG_DIR"] = str(ROOT / ".state" / "vendor-config")
os.environ["MSWEA_SILENT_STARTUP"] = "1"
sys.path.insert(0, str(ROOT / "backend" / "vendor"))

from minisweagent.agents.default import DefaultAgent  # noqa: E402
from minisweagent.context import get_context_manager  # noqa: E402
from minisweagent.context._utils import (  # noqa: E402
    N_PRESERVED_MESSAGES,
    estimate_context_tokens,
    estimate_tokens,
    is_assistant_message,
)
from minisweagent.environments.docker import DockerEnvironment, DockerEnvironmentConfig  # noqa: E402
from minisweagent.exceptions import Submitted  # noqa: E402

__all__ = [
    "N_PRESERVED_MESSAGES",
    "DefaultAgent",
    "DockerEnvironment",
    "DockerEnvironmentConfig",
    "Submitted",
    "estimate_context_tokens",
    "estimate_tokens",
    "get_context_manager",
    "is_assistant_message",
]
