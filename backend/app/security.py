"""Bearer token auth and a log filter that redacts secrets."""

import hmac
import logging
import re

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

bearer = HTTPBearer(auto_error=False)

SECRET_PATTERNS = [
    re.compile(r"(?i)(bearer\s+)([A-Za-z0-9._\-]+)"),
    re.compile(
        r"(?i)(authorization|password|passwd|token|api[_-]?key|apikey|secret|key)(\"?\s*[:=]\s*\"?)([^\s\"',&]+)"
    ),
    re.compile(r"(?i)(x-goog-api-key\W+)([^\s\"',]+)"),
]


def redact(text: str) -> str:
    for pattern in SECRET_PATTERNS:
        text = pattern.sub(
            lambda m: m.group(1) + (m.group(2) if m.lastindex and m.lastindex >= 3 else "") + "***", text
        )
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        cleaned = redact(message)
        if cleaned != message:
            record.msg, record.args = cleaned, ()
        return True


def install_log_redaction() -> None:
    root = logging.getLogger()
    for handler in root.handlers or []:
        handler.addFilter(RedactingFilter())
    for name in ("uvicorn", "uvicorn.access", "uvicorn.error", "httpx", "app"):
        logging.getLogger(name).addFilter(RedactingFilter())


def require_token(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> None:
    expected = request.app.state.ctx.settings.effective_api_token
    if not expected:
        raise HTTPException(503, "API_TOKEN ist nicht konfiguriert.")
    given = creds.credentials if creds else ""
    if not hmac.compare_digest(given.encode(), expected.encode()):
        raise HTTPException(401, "Ungültiges oder fehlendes Token.")
