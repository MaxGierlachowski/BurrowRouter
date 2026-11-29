import logging
import re
import subprocess
from pathlib import Path

from app.security import RedactingFilter, redact

REPO = Path(__file__).resolve().parents[2]


def test_redact_patterns() -> None:
    assert "abc123" not in redact("GET https://api.tomtom.com/x?key=abc123&foo=1")
    assert "s3cr3t" not in redact('{"password": "s3cr3t"}')
    assert "eyJhbGciOi" not in redact("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.x.y")
    assert "AIzaSyX" not in redact("X-Goog-Api-Key: AIzaSyXXXXXXXX")


def test_log_records_are_redacted(caplog) -> None:  # type: ignore[no-untyped-def]
    logger = logging.getLogger("app.test")
    logger.addFilter(RedactingFilter())
    with caplog.at_level(logging.INFO):
        logger.info("calling %s", "https://api.tomtom.com/routing?key=SECRETKEY123")
        logger.info("login password=hunter2 token=abc.def")
    text = caplog.text
    assert "SECRETKEY123" not in text and "hunter2" not in text and "abc.def" not in text


def test_no_secrets_committed() -> None:
    files = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True).stdout.split()
    patterns = [
        re.compile(p) for p in (r"sk-ant-[A-Za-z0-9_-]{20,}", r"AIza[0-9A-Za-z_-]{35}", r"BEGIN (RSA|EC) PRIVATE KEY")
    ]
    assert ".env" not in files
    for name in files:
        path = REPO / name
        if not path.is_file() or path.suffix in (".png", ".jpg", ".lock") or "node_modules" in name:
            continue
        text = path.read_text(errors="ignore")
        for p in patterns:
            assert not p.search(text), f"secret-like string in {name}"
