"""Make the Lambda and AgentCore application packages importable in tests."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app" / "VideoDigestAgent"))
sys.path.insert(0, str(ROOT / "functions" / "scout"))
