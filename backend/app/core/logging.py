"""Structured application logging setup with sensitive-value redaction."""

import logging
import re
import sys
from typing import Any

# Redact JWTs, Bearer tokens, query-string tokens, auth headers, and API keys.
_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(authorization\s*[:=]\s*['\"]?)(bearer\s+)?[^\s,'\"&}]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1[REDACTED]"),
    (
        re.compile(r"(?i)([?&;\s\"'](?:access_)?token=)[^&\s\"'#,}]+"),
        r"\1[REDACTED]",
    ),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"), "[REDACTED_JWT]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"(?i)\brediss?://[^\s'\",}]+"), "[REDACTED_REDIS_URL]"),
)


def redact_sensitive_text(value: str) -> str:
    """Return ``value`` with credentials, JWTs, and API keys masked."""
    masked = value
    for pattern, replacement in _REDACTION_PATTERNS:
        masked = pattern.sub(replacement, masked)
    return masked


def _redact_arg(arg: Any) -> Any:
    if isinstance(arg, str):
        return redact_sensitive_text(arg)
    return arg


class SensitiveDataFilter(logging.Filter):
    """Logging filter that strips tokens and authorization headers before emission."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_sensitive_text(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(_redact_arg(arg) for arg in record.args)
            elif isinstance(record.args, dict):
                record.args = {k: _redact_arg(v) for k, v in record.args.items()}
        return True


def _ensure_filter(target: logging.Logger | logging.Handler, filt: logging.Filter) -> None:
    if not any(isinstance(existing, SensitiveDataFilter) for existing in target.filters):
        target.addFilter(filt)


def configure_logging(level: str = "INFO") -> None:
    """Configure root and Uvicorn logging with automatic secret/token redaction."""
    log_level = getattr(logging, level.upper(), logging.INFO)
    redaction_filter = SensitiveDataFilter()

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )

    root_logger = logging.getLogger()
    root_logger.setLevel(log_level)

    if not root_logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(formatter)
        root_logger.addHandler(handler)
    else:
        for handler in root_logger.handlers:
            handler.setFormatter(formatter)
            handler.setLevel(log_level)

    for handler in root_logger.handlers:
        _ensure_filter(handler, redaction_filter)

    # Also protect Uvicorn loggers/handlers (e.g. access logs containing request paths).
    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uv_logger = logging.getLogger(logger_name)
        _ensure_filter(uv_logger, redaction_filter)
        for handler in uv_logger.handlers:
            _ensure_filter(handler, redaction_filter)

    # Reduce noisy third-party debug logs
    logging.getLogger("pymongo").setLevel(logging.WARNING)
    logging.getLogger("motor").setLevel(logging.WARNING)
