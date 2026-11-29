"""Loader for the mock fixture files in backend/fixtures/mock."""

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


@lru_cache
def load(name: str) -> Any:
    return json.loads((FIXTURES / "mock" / f"{name}.json").read_text())
