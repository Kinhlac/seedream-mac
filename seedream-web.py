#!/usr/bin/env python3
"""Run the local web UI: ./seedream-web.py [--port 9000] [--no-browser]."""

import os
import sys

ROOT = os.path.dirname(os.path.realpath(__file__))
VENV = os.path.join(ROOT, ".venv")
VENV_PYTHON = (
    os.path.join(VENV, "Scripts", "python.exe")
    if os.name == "nt"
    else os.path.join(VENV, "bin", "python")
)

# Use the project's virtualenv when there is one, so dependencies just work.
if os.path.exists(VENV_PYTHON) and os.path.realpath(sys.prefix) != os.path.realpath(VENV):
    if os.name == "nt":
        # Windows has no real exec: os.execv returns control to the console at
        # once and breaks Ctrl+C, so run the venv Python as a child instead.
        import subprocess

        try:
            sys.exit(subprocess.call([VENV_PYTHON, os.path.abspath(__file__), *sys.argv[1:]]))
        except KeyboardInterrupt:
            sys.exit(130)
    os.execv(VENV_PYTHON, [VENV_PYTHON, *sys.argv])

sys.path.insert(0, os.path.join(ROOT, "src"))

try:
    from seedream.server.app import main
except ModuleNotFoundError as error:
    sys.exit(f"cannot start: {error}; expected the code in {os.path.join(ROOT, 'src', 'seedream')}")

if __name__ == "__main__":
    main()
