import logging
from typing import Any

from homelab_logging import setup_logging, get_logger
from homelab_logging.config import LoggingConfig

setup_logging(LoggingConfig(project="my-media-manager", service="backend"))

# httpx logs every request at INFO with its full URL, and the TMDB and OMDb
# keys travel in the query string. Keep those lines out of the log; warnings
# and errors from the HTTP client still come through. urllib3 (under requests) logs
# each request line, query string included, at DEBUG.
QUIET_HTTP_LOGGERS = ("httpx", "httpcore", "urllib3")
for _name in QUIET_HTTP_LOGGERS:
    logging.getLogger(_name).setLevel(logging.WARNING)

logger = get_logger(__name__)


def log_file_operation(
    operation: str,
    path: str,
    success: bool,
    **kwargs: Any
) -> None:
    """Log file operations with structured data"""
    logger.info(
        "file_operation",
        operation=operation,
        path=path,
        success=success,
        **kwargs
    )


def log_scan_progress(
    scan_id: str,
    current_path: str,
    processed: int,
    total: int,
    **kwargs: Any
) -> None:
    """Log scan progress"""
    logger.info(
        "scan_progress",
        scan_id=scan_id,
        current_path=current_path,
        processed=processed,
        total=total,
        percentage=round((processed / total) * 100, 2) if total > 0 else 0,
        **kwargs
    )
