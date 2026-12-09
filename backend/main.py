"""Launcher: `python main.py` from backend/ (same as `uvicorn app.main:app`).

Env: HOST (default 0.0.0.0), PORT (8000), RELOAD (false), LOG_LEVEL (info), FRONTEND_DIST (../frontend/dist).
"""

import os
import sys

if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from app.main import run

    run()