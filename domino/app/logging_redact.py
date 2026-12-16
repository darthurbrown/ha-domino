"""Keep tokens out of log lines.

The Supervisor token lives in memory only. This filter is a backstop for the
case where a library includes it in an exception message.
"""

from __future__ import annotations

import logging
import os
import re

_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")


class RedactFilter(logging.Filter):
    def __init__(self) -> None:
        super().__init__()
        self._secrets: list[str] = []

    def add(self, secret: str | None) -> None:
        if secret and len(secret) >= 6 and secret not in self._secrets:
            self._secrets.append(secret)

    def apply(self, message: str) -> str:
        redacted = message
        for secret in self._secrets:
            if secret in redacted:
                redacted = redacted.replace(secret, "[redacted]")
        return _JWT.sub("[redacted]", redacted)

    def filter(self, record: logging.LogRecord) -> bool:
        _rewrite(record)
        return True


def _rewrite(record: logging.LogRecord) -> None:
    try:
        message = record.getMessage()
    except Exception:
        return
    redacted = REDACT.apply(message)
    if redacted != message:
        record.msg = redacted
        record.args = ()


REDACT = RedactFilter()
_installed = False


def install() -> None:
    """Redact tokens on every log record, including ones from libraries."""
    global _installed
    if not _installed:
        # A filter on the root logger does not see records that propagate
        # from a child. The record factory runs for every logger.
        base = logging.getLogRecordFactory()

        def factory(*args, **kwargs):
            record = base(*args, **kwargs)
            _rewrite(record)
            return record

        logging.setLogRecordFactory(factory)
        _installed = True
    root = logging.getLogger()
    if REDACT not in root.filters:
        root.addFilter(REDACT)
    REDACT.add(os.environ.get("SUPERVISOR_TOKEN"))
    REDACT.add(os.environ.get("HA_TOKEN"))
    REDACT.add(os.environ.get("HA_URL"))
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("websockets").setLevel(logging.WARNING)
