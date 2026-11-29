import pytest

from app.config import Settings
from app.context import AppContext
from app.db import Database
from app.registry import build_context


@pytest.fixture
def settings(tmp_path) -> Settings:  # type: ignore[no-untyped-def]
    return Settings(_env_file=None, providers="mock", api_token="test-token", data_dir=tmp_path)  # type: ignore[call-arg]


@pytest.fixture
def ctx(settings: Settings) -> AppContext:
    return build_context(settings, Database(":memory:"))
