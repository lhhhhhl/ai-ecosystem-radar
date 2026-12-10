"""Zero-dependency single-command launcher for AI Ecosystem Radar (L0 -> L4 + Web Workbench)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "services" / "python-agent" / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from radar_agent.gateway.server import main

if __name__ == "__main__":
    main()
