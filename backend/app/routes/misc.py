from fastapi import APIRouter, Depends

from app.context import AppContext
from app.models import ProviderStatus
from app.routes.deps import get_ctx

router = APIRouter(tags=["misc"])


@router.get("/providers/status")
async def providers_status(ctx: AppContext = Depends(get_ctx)) -> list[ProviderStatus]:
    return ctx.health.report()
