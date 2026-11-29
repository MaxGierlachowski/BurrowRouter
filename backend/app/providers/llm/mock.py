"""Deterministic stand-in for the LLM (PROVIDERS=mock and tests).

It recognises a handful of German requests, calls the same tools the real model would,
and phrases the answer only from numbers found in the tool results.
"""

import json
import re
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

from app.providers.llm.base import LlmTurn, ToolCall

AMENITY_WORDS = {
    "mcdonald": "McDonald's",
    "mäci": "McDonald's",
    "maci": "McDonald's",
    "mcd": "McDonald's",
    "burger king": "Burger King",
    "billa": "Billa",
    "spar": "Spar",
    "supermarkt": "Supermarkt",
    "toilette": "Toilette",
    "klo": "Toilette",
    "wc": "Toilette",
    "essen": "Restaurant",
    "restaurant": "Restaurant",
}


class MockLlm:
    name = "mock_llm"

    async def turn(
        self,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_text: Callable[[str], Awaitable[None]],
    ) -> LlmTurn:
        user_idx = max(i for i, m in enumerate(messages) if m["role"] == "user" and isinstance(m["content"], str))
        text = messages[user_idx]["content"].lower()
        results = [
            json.loads(block["content"])
            for m in messages[user_idx + 1 :]
            if m["role"] == "user"
            for block in m["content"]
        ]
        plan_id = _plan_id(system)
        plan = _plan_summary(system)
        step = _next(text, plan_id, plan, results)
        if isinstance(step, ToolCall):
            content = [{"type": "tool_use", "id": step.id, "name": step.name, "input": step.input}]
            return LlmTurn(
                content=content,
                tool_calls=[step],
                text="",
                stop_reason="tool_use",
                input_tokens=len(system) // 4,
                output_tokens=20,
            )
        for word in re.findall(r"\S+\s*", step):
            await on_text(word)
        return LlmTurn(
            content=[{"type": "text", "text": step}],
            tool_calls=[],
            text=step,
            stop_reason="end_turn",
            input_tokens=len(system) // 4,
            output_tokens=len(step) // 4,
        )


def _call(name: str, **args: Any) -> ToolCall:
    return ToolCall(id=f"toolu_mock_{uuid.uuid4().hex[:8]}", name=name, input=args)


def _plan_id(system: str) -> str | None:
    m = re.search(r"AKTUELLER_PLAN_ID: (\w+)", system)
    return m.group(1) if m else None


def _plan_summary(system: str) -> dict[str, Any]:
    for line in system.splitlines():
        if line.startswith("{"):
            try:
                return json.loads(line)  # type: ignore[no-any-return]
            except ValueError:
                return {}
    return {}


def _next(text: str, plan_id: str | None, plan: dict[str, Any], results: list[dict[str, Any]]) -> ToolCall | str:
    amenity = next((v for k, v in AMENITY_WORDS.items() if k in text), None)
    soc_wish = re.search(r"(\d{1,2})\s*%", text)
    later = re.search(r"(eine|einer|zwei|drei|\d)\s*stunden?\s*(später|früher)", text)
    no_stop = re.search(r"ohne\s+(lade)?stopp|ohne\s+(zu\s+)?laden|keine[nr]?\s+(lade)?stopps?", text)
    destination = re.search(r"nach\s+([a-zäöüß.\- ]+?)(?:\s+ohne|\s+mit|[?.!,]|$)", text)

    if no_stop and destination:
        if not results:
            return _call("get_vehicle_status")
        if len(results) == 1:
            return _call("plan_route", destination=destination.group(1).strip().title())
        return _no_stop_answer(results[0], results[1])
    if amenity and plan_id:
        if not results:
            return _call(
                "find_chargers_with_amenity", plan_id=plan_id, amenity_query=amenity, position_hint=_position(text)
            )
        return _amenity_answer(amenity, results[0])
    if later and plan_id:
        hours = {"eine": 1, "einer": 1, "zwei": 2, "drei": 3}.get(later.group(1)) or int(later.group(1))
        if later.group(2) == "früher":
            hours = -hours
        if not results:
            depart = datetime.fromisoformat(plan["depart_iso"]) if plan.get("depart_iso") else datetime.now()
            new = (depart + timedelta(hours=hours)).isoformat()
            return _call("update_preferences", plan_id=plan_id, changes={"depart_at": new})
        return _change_answer(results[0], "Mit der neuen Abfahrtszeit")
    if soc_wish and plan_id and ("ankomm" in text or "ankunft" in text):
        if not results:
            return _call(
                "update_preferences",
                plan_id=plan_id,
                changes={"min_soc_at_destination_percent": float(soc_wish.group(1))},
            )
        return _change_answer(results[0], "Mit der neuen Mindestreserve am Ziel")
    if "mehr akku" in text and plan_id:
        if not results:
            current = plan.get("preferences", {}).get("min_soc_at_destination_percent", 15)
            return _call(
                "update_preferences", plan_id=plan_id, changes={"min_soc_at_destination_percent": min(60, current + 15)}
            )
        return _change_answer(results[0], "Mit mehr Reserve am Ziel")
    if "weniger" in text and "stopp" in text and plan_id:
        if not results:
            return _call("update_preferences", plan_id=plan_id, changes={"max_charge_to_percent": 90})
        return _change_answer(results[0], "Mit höherem Ladeziel")
    if destination and any(w in text for w in ("plan", "route", "fahr")):
        if not results:
            return _call("plan_route", destination=destination.group(1).strip().title())
        return _change_answer(results[0], "Neuer Plan")
    if any(w in text for w in ("akku", "status", "reichweite", "geladen")):
        if not results:
            return _call("get_vehicle_status")
        st = results[0]
        return f"Der Akku steht bei {st['soc_percent']:.0f} %, Reichweite laut Auto {st['range_km']:.0f} km."
    return (
        "Dabei kann ich leider nicht helfen. Ich plane Routen und Ladestopps für euren Polestar 4, "
        "zum Beispiel „Stopp mit Essen“ oder „Ankunft mit mehr Akku“."
    )


def _position(text: str) -> dict[str, Any]:
    km = re.search(r"nach\s+(\d+)\s*km", text)
    if km:
        return {"after_km": float(km.group(1))}
    city = re.search(r"\b(?:bei|in|vor|nach)\s+(graz|maribor|linz|salzburg|amstetten|wiener neustadt|melk)", text)
    if city:
        return {"near_city": city.group(1).title()}
    return {"fraction_of_route": 0.5}


def _amenity_answer(amenity: str, res: dict[str, Any]) -> str:
    if "error" in res:
        return f"Das hat nicht geklappt: {res['error']}"
    if not res.get("found"):
        alt = " Ich kann stattdessen einen Stopp an einer Raststation oder an einer anderen Stelle suchen."
        return f"{res['message']} Gesucht habe ich so: {'; '.join(res['attempts'])}.{alt}"
    b = res["best"]
    text = (
        f"Vorschlag: Ladestopp bei {b['charger']} ({b['max_kw']} kW), {b['amenity']} ist {b['amenity_distance_m']} m "
        f"entfernt. Du kommst dort mit {b['arrival_soc_percent']} % an und lädst in {b['charge_min']} min auf "
        f"{b['departure_soc_percent']} %. Ankunft am Ziel mit {b['destination_arrival_soc_percent']} %, "
        f"insgesamt {b['diff']['delta_total_min']:+.0f} min gegenüber dem aktuellen Plan."
    )
    if res.get("alternatives"):
        a = res["alternatives"][0]
        text += f" Alternative: {a['charger']} mit {a['amenity']} ({a['amenity_distance_m']} m)."
    return text


def _change_answer(res: dict[str, Any], lead: str) -> str:
    if "error" in res:
        return f"Das hat nicht geklappt: {res['error']}"
    if not res.get("feasible"):
        tips = " oder ".join(res.get("suggestions", [])[:2])
        return f"Das geht leider nicht: {res.get('error')}" + (f" Möglich wäre: {tips}." if tips else "")
    stops = len(res.get("charging_stops", []))
    text = (
        f"{lead}: {stops} Ladestopp(s), Ankunft mit {res['arrival_soc_percent']} %, Gesamtzeit {res['total_min']} min."
    )
    if "diff" in res:
        text += f" Gegenüber bisher: {res['diff']['summary']}."
    return text


def _no_stop_answer(status: dict[str, Any], res: dict[str, Any]) -> str:
    soc, rng = status.get("soc_percent"), status.get("range_km")
    car = (
        f"Das Auto hat gerade {soc:.0f} % und laut Bordcomputer {rng:.0f} km Reichweite."
        if soc is not None and rng
        else ""
    )
    if not res.get("feasible"):
        return f"Ohne Ladestopp geht das nicht. {car} {res.get('error')}".strip()
    stops = res.get("charging_stops", [])
    if not stops:
        return f"Das geht ohne Ladestopp: {res['distance_km']} km, Ankunft mit {res['arrival_soc_percent']} %."
    return (
        f"Ohne Ladestopp geht das nicht: Die Strecke ist {res['distance_km']} km lang. {car} "
        f"Machbar ist es mit {len(stops)} Ladestopp(s) und Ankunft mit {res['arrival_soc_percent']} %, "
        f"das habe ich als Vorschlag vorbereitet."
    )
