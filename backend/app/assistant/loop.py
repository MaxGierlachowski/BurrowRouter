"""Assistant turn: LLM with tools, limits, conversation storage and a proposed plan."""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from app.assistant.numbers import unsupported_numbers
from app.assistant.prompt import SYSTEM_PROMPT, context_block
from app.assistant.tools import LOCAL_TZ, TOOLS, ToolRunner, plan_summary
from app.context import AppContext
from app.planner.diff import diff_plans
from app.providers.llm.base import LlmError

log = logging.getLogger(__name__)

Emit = Callable[[str, dict[str, Any]], Awaitable[None]]
MAX_ROUNDS = 10


async def run_turn(ctx: AppContext, plan_id: str | None, text: str, emit: Emit) -> None:
    s = ctx.settings
    base = ctx.db.get_plan(plan_id) if plan_id else None
    if plan_id and base is None:
        await emit("error", {"message": "Plan nicht gefunden."})
        return
    if ctx.llm is None:
        await emit(
            "error",
            {
                "message": "Der Assistent ist nicht konfiguriert (ANTHROPIC_API_KEY fehlt). "
                "Die restliche App funktioniert normal."
            },
        )
        return
    root = base.root_id if base else "global"
    summary = plan_summary(base) if base else None
    system = SYSTEM_PROMPT + "\n" + context_block(summary, datetime.now(LOCAL_TZ).strftime("%Y-%m-%d %H:%M"))
    history = [{"role": m["role"], "content": m["text"]} for m in ctx.db.messages(root, s.assistant_history_messages)]
    messages: list[dict[str, Any]] = [*_alternating(history), {"role": "user", "content": text}]
    runner = ToolRunner(ctx, base)
    texts: list[str] = []
    usage = [0, 0]
    calls = 0

    async def on_text(delta: str) -> None:
        await emit("text", {"delta": delta})

    try:
        async with asyncio.timeout(s.assistant_timeout_s):
            for _ in range(MAX_ROUNDS):
                turn = await ctx.llm.turn(system, messages, TOOLS, on_text)
                usage[0] += turn.input_tokens
                usage[1] += turn.output_tokens
                if turn.text:
                    texts.append(turn.text)
                messages.append({"role": "assistant", "content": turn.content})
                if not turn.tool_calls:
                    break
                results = []
                for call in turn.tool_calls:
                    calls += 1
                    if calls > s.assistant_max_tool_calls:
                        result, is_error = (
                            {"error": "Limit an Tool-Aufrufen erreicht. Antworte jetzt mit dem, was du hast."},
                            True,
                        )
                    else:
                        await emit("tool", {"name": call.name, "status": "start"})
                        result, is_error = await runner.run(call.name, call.input)
                        await emit("tool", {"name": call.name, "status": "error" if is_error else "done"})
                    results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": call.id,
                            "is_error": is_error,
                            "content": json.dumps(result, ensure_ascii=False, default=str),
                        }
                    )
                messages.append({"role": "user", "content": results})
    except TimeoutError:
        await emit("error", {"message": "Der Assistent hat zu lange gebraucht. Bitte nochmal versuchen."})
        return
    except LlmError as exc:
        await emit("error", {"message": f"Assistent nicht erreichbar: {exc}. Die restliche App funktioniert normal."})
        return

    answer = "\n\n".join(texts).strip() or "Ich habe dazu leider keine Antwort."
    missing = unsupported_numbers(answer, [*runner.results, json.dumps(summary or {}, ensure_ascii=False)])
    if missing:
        log.warning("assistant answer contains numbers without a tool source: %s", missing)

    proposal = runner.proposal
    diff = diff_plans(base, proposal).model_dump(mode="json") if (base and proposal) else None
    ctx.db.add_message(root, "user", text, plan_id=plan_id)
    ctx.db.add_message(
        root,
        "assistant",
        answer,
        plan_id=plan_id,
        proposed_plan_id=proposal.id if proposal else None,
        usage=(usage[0], usage[1]),
    )
    log.info("assistant turn: %d tool calls, %d input tokens, %d output tokens", calls, usage[0], usage[1])
    if proposal:
        await emit("proposal", {"proposed_plan_id": proposal.id, "diff": diff})
    await emit(
        "done",
        {
            "text": answer,
            "input_tokens": usage[0],
            "output_tokens": usage[1],
            "tool_calls": calls,
            "unsupported_numbers": missing,
        },
    )


def _alternating(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The API needs user/assistant alternation starting with user: merge or drop as needed."""
    out: list[dict[str, Any]] = []
    for msg in history:
        if out and out[-1]["role"] == msg["role"]:
            out[-1] = {"role": msg["role"], "content": out[-1]["content"] + "\n" + msg["content"]}
        else:
            out.append(dict(msg))
    while out and out[0]["role"] != "user":
        out.pop(0)
    if out and out[-1]["role"] == "user":
        out.pop()  # a dangling user message without answer
    return out
