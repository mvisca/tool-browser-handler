"""Test-only launcher: runs the CLI with the confirmation challenge replaced by the result in FAKE_CHALLENGE.

Lives under tests/ on purpose: shipped code (bin/, lib/) has no switch that changes the challenge.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))

from browser_handler import security  # noqa: E402
from browser_handler.cli.__main__ import main  # noqa: E402

security.run_challenge = lambda *a, **kw: os.environ.get("FAKE_CHALLENGE", "cancel")

if __name__ == "__main__":
    sys.exit(main())
