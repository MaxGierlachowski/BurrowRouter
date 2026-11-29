from fastapi import HTTPException, Request

from app.context import AppContext
from app.models import Plan


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx  # type: ignore[no-any-return]


def load_plan(ctx: AppContext, plan_id: str) -> Plan:
    plan = ctx.db.get_plan(plan_id)
    if plan is None:
        raise HTTPException(404, f"Plan {plan_id} nicht gefunden.")
    return plan
