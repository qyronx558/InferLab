"""Redacted local error records: type and code location only, never messages or input.

Exception text can contain SQL values, prompts or paths, so it is deliberately omitted.
Nothing is sent anywhere. INFERLAB_ERROR_LOG_FILE adds a size-bounded local file.
"""

import logging
import os
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

logger = logging.getLogger("inferlab.errors")
MAX_BYTES = 1_000_000
BACKUPS = 4


def configure() -> None:
    """Attach handlers once per process. Uvicorn does not configure this logger."""
    if logger.handlers:
        return
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    path = os.getenv("INFERLAB_ERROR_LOG_FILE")
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        handlers.append(
            RotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8")
        )
    for handler in handlers:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


def record(event: str, error: BaseException, reference: str = "-") -> None:
    frames = traceback.extract_tb(error.__traceback__)
    where = f"{Path(frames[-1].filename).name}:{frames[-1].lineno}" if frames else "unknown"
    logger.error("%s ref=%s type=%s at=%s", event, reference, type(error).__name__, where)
