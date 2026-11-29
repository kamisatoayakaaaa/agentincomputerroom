"""The container's only entry point; host publishing stays loopback-only."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from web_server import main

if __name__ == "__main__":
    raise SystemExit(main(["--container", "--no-browser", "--port", os.environ.get("JAVA_AGENT_PORT", "8765")]))
