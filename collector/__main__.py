"""Runs the daily collector from the command line (or from the daily scheduled task).

Logs go to the console and to logs/collector.log, which keeps the last few runs.

Typical usage example:

  .venv/Scripts/python -m collector                    # Full run.
  .venv/Scripts/python -m collector --review-games 0   # Skip reviews (much faster).
"""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import sys
import time
from pathlib import Path

import psycopg

from collector import daily, db
from collector.http_client import HttpClient
from collector.steam import SteamClient

logger = logging.getLogger("collector")

LOG_FILE = Path(__file__).resolve().parents[1] / "logs" / "collector.log"
LOG_FILE_BYTES = 1_000_000
LOG_FILES_KEPT = 5


def setup_logging(log_file: Path) -> None:
    """Sends logs to the console and to a log file that rolls over when it gets big.

    Args:
        log_file: Where to write the log.
    """
    log_file.parent.mkdir(parents=True, exist_ok=True)
    file_handler = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=LOG_FILE_BYTES, backupCount=LOG_FILES_KEPT, encoding="utf-8"
    )
    file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    # force=True replaces any logging setup made earlier, so the log file always gets written.
    logging.basicConfig(level=logging.INFO, handlers=[console, file_handler], force=True)


def main(argv: list[str] | None = None) -> int:
    """Runs the collector once.

    Args:
        argv: Command-line arguments. Uses ``sys.argv[1:]`` if not given.

    Returns:
        Exit code: 0 if the run finished (even if some games had problems), 1 if it couldn't
        run at all, 2 if DATABASE_URL isn't set.
    """
    parser = argparse.ArgumentParser(prog="python -m collector", description=__doc__)
    parser.add_argument(
        "--review-games",
        type=int,
        default=daily.REVIEW_GAMES_PER_RUN,
        help="most games to refresh reviews for (0 skips reviews)",
    )
    parser.add_argument("--log-file", type=Path, default=LOG_FILE, help="where to write the log")
    args = parser.parse_args(argv)
    setup_logging(args.log_file)

    try:
        url = db.database_url()
    except db.MissingDatabaseUrlError as exc:
        logger.error("%s", exc)
        return 2
    started = time.monotonic()
    http = HttpClient()
    try:
        with db.connect(url) as conn:
            report = daily.run(conn, SteamClient(http), http, review_games=args.review_games)
    except psycopg.Error as exc:
        logger.error("Database error, run stopped: %s", db.redact(str(exc), url))
        return 1
    minutes = (time.monotonic() - started) / 60
    logger.info("Done in %.1f minutes: %s", minutes, report.summary())
    return 0


if __name__ == "__main__":
    sys.exit(main())
