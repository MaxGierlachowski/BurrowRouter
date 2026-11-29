import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.assistant.loop import run_turn
from app.context import AppContext
from app.models import AssistantMessageRequest
from app.routes.deps import get_ctx, load_plan

router = APIRouter(tags=["assistant"])


@router.post("/assistant/messages", response_class=StreamingResponse)
async def assistant_message(body: AssistantMessageRequest, ctx: AppContext = Depends(get_ctx)) -> StreamingResponse:
    """Server-sent events: text (delta), tool (status), proposal (plan id + diff), done, error."""
    queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

    async def emit(event: str, data: dict[str, Any]) -> None:
        await queue.put((event, data))

    async def worker() -> None:
        try:
            await run_turn(ctx, body.plan_id, body.text, emit)
        except Exception as exc:  # never leave the client hanging
            await queue.put(("error", {"message": f"Interner Fehler: {type(exc).__name__}"}))
            raise
        finally:
            await queue.put(None)

    async def stream() -> AsyncIterator[str]:
        task = asyncio.create_task(worker())
        try:
            while (item := await queue.get()) is not None:
                event, data = item
                yield f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@router.get("/assistant/conversations/{plan_id}")
async def conversation(plan_id: str, ctx: AppContext = Depends(get_ctx)) -> list[dict[str, Any]]:
    plan = load_plan(ctx, plan_id)
    return ctx.db.messages(plan.root_id)
