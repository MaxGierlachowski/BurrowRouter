"""Vehicle data provider interface."""

from typing import Protocol

from app.models import VehicleStatus


class VehicleProvider(Protocol):
    name: str

    async def fetch(self) -> VehicleStatus:
        """Read the latest status from the source. Raises ProviderError on failure."""
        ...

    async def close(self) -> None: ...
