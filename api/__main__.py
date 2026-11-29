"""Starts the app: the Python API and the Vite page, together, with one command.

The API runs on port 8000 and the page on port 5173. Vite passes any ``/api`` request on to the
API. Nothing opens by itself; open the printed link in your browser. Press Ctrl+C to stop both.

Typical usage example:

  .venv/Scripts/python -m api
"""

from __future__ import annotations

import argparse
import logging
import shutil
import subprocess
import sys
import time
from pathlib import Path

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
API_PORT = 8000
PAGE_URL = "http://localhost:5173"


def api_command(port: int) -> list[str]:
    """Builds the command that runs the API, reloading when Python code changes.

    Args:
        port: Port for the API.

    Returns:
        The command as a list of arguments.
    """
    return [
        sys.executable, "-m", "uvicorn", "api.main:app",
        "--host", "127.0.0.1", "--port", str(port),
        "--reload", "--reload-dir", "api", "--reload-dir", "collector",
    ]  # fmt: skip


def _kill_tree(process: subprocess.Popen) -> None:
    """Stops a process and everything it started.

    On Windows, npm starts Vite as a separate child process, and stopping npm alone would leave
    Vite running, so the whole tree gets stopped with taskkill.

    Args:
        process: The process to stop.
    """
    taskkill = shutil.which("taskkill") if sys.platform == "win32" else None
    if taskkill:
        # Fixed command with a process ID we started ourselves.
        command = [taskkill, "/T", "/F", "/PID", str(process.pid)]
        subprocess.run(command, capture_output=True, check=False)  # noqa: S603
    else:
        process.terminate()


def _stop(processes: list[subprocess.Popen]) -> None:
    """Stops the processes we started.

    Args:
        processes: The running processes.
    """
    for process in processes:
        if process.poll() is None:
            _kill_tree(process)
    for process in processes:
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


def _wait(processes: list[subprocess.Popen]) -> int:
    """Waits until one of the processes stops, or the user presses Ctrl+C.

    Args:
        processes: The running processes.

    Returns:
        The exit code of the process that stopped first, or 0 after Ctrl+C.
    """
    try:
        while True:
            for process in processes:
                code = process.poll()
                if code is not None:
                    return code
            time.sleep(0.5)
    except KeyboardInterrupt:
        return 0


def main(argv: list[str] | None = None) -> int:
    """Runs the API and the Vite page until one stops or Ctrl+C is pressed.

    Args:
        argv: Command-line arguments. Uses ``sys.argv[1:]`` if not given.

    Returns:
        Exit code.
    """
    parser = argparse.ArgumentParser(prog="python -m api", description=__doc__)
    parser.add_argument("--api-only", action="store_true", help="only run the API")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    npm = shutil.which("npm")
    if not args.api_only and (npm is None or not (WEB / "node_modules").exists()):
        logger.error("Run `npm install` in the web/ folder first (needs Node.js).")
        return 1
    # Both commands are fixed lists built here, not user input.
    processes = [subprocess.Popen(api_command(API_PORT), cwd=ROOT)]  # noqa: S603
    if not args.api_only:
        processes.append(subprocess.Popen([npm, "run", "dev"], cwd=WEB))  # noqa: S603
        logger.info("Open %s in your browser. Press Ctrl+C to stop.", PAGE_URL)
    try:
        return _wait(processes)
    finally:
        _stop(processes)


if __name__ == "__main__":
    sys.exit(main())
