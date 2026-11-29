from app.models import VehicleStatus
from app.providers.health import ProviderError
from app.vehicle_service import VehicleService


class FlakyProvider:
    name = "flaky"

    def __init__(self) -> None:
        self.calls = 0
        self.fail = False

    async def fetch(self) -> VehicleStatus:
        from app.db import utcnow

        self.calls += 1
        if self.fail:
            raise ProviderError("flaky", "network", "offline")
        return VehicleStatus(soc_percent=55, measured_at=utcnow(), fetched_at=utcnow(), source="polestar")

    async def close(self) -> None:
        return None


async def test_cache_backoff_and_manual_override(ctx) -> None:  # type: ignore[no-untyped-def]
    provider = FlakyProvider()
    svc = VehicleService(provider, ctx.db, ctx.settings, ctx.health)  # type: ignore[arg-type]
    assert (await svc.status()).soc_percent == 55
    await svc.status()
    await svc.status(refresh=True)  # within 60 s: no new fetch
    assert provider.calls == 1

    svc.last_fetch_at = None
    provider.fail = True
    st = await svc.status()
    assert st.soc_percent == 55 and st.last_error == "offline"  # last snapshot survives
    calls = provider.calls
    await svc.status(refresh=True)  # backoff active: no hammering
    assert provider.calls == calls

    manual = await svc.set_manual(42)
    assert manual.source == "manual" and manual.soc_percent == 42


async def test_stale_snapshot_is_flagged(ctx) -> None:  # type: ignore[no-untyped-def]
    from datetime import timedelta

    from app.db import utcnow

    old = VehicleStatus(soc_percent=70, measured_at=utcnow() - timedelta(hours=2), source="polestar")
    await ctx.vehicle.ingest(old)
    ctx.vehicle.next_allowed_at = utcnow() + timedelta(minutes=5)  # simulate open circuit
    st = await ctx.vehicle.status()
    assert st.stale and any("2 h" in w for w in st.warnings)
