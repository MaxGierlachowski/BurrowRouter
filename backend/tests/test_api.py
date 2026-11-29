"""End-to-end through HTTP in mock mode (acceptance 1, 3, 6, 12)."""

import json

import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.main import app

AUTH = {"Authorization": "Bearer test-token"}


@pytest.fixture
def client(tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    settings = Settings(_env_file=None, providers="mock", api_token="test-token", data_dir=tmp_path)  # type: ignore[call-arg]
    get_settings.cache_clear()
    monkeypatch.setattr("app.main.get_settings", lambda: settings)
    with TestClient(app) as c:
        yield c


def sse(response_text: str) -> list[tuple[str, dict]]:  # type: ignore[type-arg]
    events = []
    for block in response_text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in lines:
            events.append((lines["event"], json.loads(lines["data"])))
    return events


def chat(client: TestClient, plan_id: str | None, text: str) -> list[tuple[str, dict]]:  # type: ignore[type-arg]
    r = client.post("/assistant/messages", json={"plan_id": plan_id, "text": text}, headers=AUTH)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    return sse(r.text)


def test_auth_required(client: TestClient) -> None:
    assert client.get("/health").status_code == 200
    assert client.get("/vehicle/status").status_code == 401
    assert client.get("/vehicle/status", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/vehicle/status", headers=AUTH).status_code == 200


def test_status_manual_override(client: TestClient) -> None:
    st = client.get("/vehicle/status", headers=AUTH).json()
    assert st["source"] == "mock" and st["soc_percent"] == 80 and st["measured_at"] and "age_minutes" in st
    manual = client.post("/vehicle/status/manual", json={"soc_percent": 33}, headers=AUTH).json()
    assert manual["source"] == "manual" and manual["soc_percent"] == 33
    assert client.post("/vehicle/status/manual", json={"soc_percent": 120}, headers=AUTH).status_code == 422


def test_demo_flow_chat_accept_discard(client: TestClient) -> None:  # acceptance 1 and 6
    plan = client.post("/plans", json={"destination": {"query": "Zagreb"}}, headers=AUTH).json()
    assert plan["feasible"] and plan["origin"]["name"] == "Autostandort"
    pid = plan["id"]

    events = chat(client, pid, "Plane mir einen Ladestopp bei einem McDonald's ungefähr nach der Hälfte")
    kinds = [e for e, _ in events]
    assert "text" in kinds and kinds[-1] == "done" and "proposal" in kinds
    proposal = next(d for e, d in events if e == "proposal")
    diff = proposal["diff"]
    assert "min" in diff["summary"] and diff["delta_arrival_soc_percent"] is not None
    new_id = proposal["proposed_plan_id"]
    proposed = client.get(f"/plans/{new_id}", headers=AUTH).json()
    assert proposed["status"] == "proposed"

    # discard: original stays current and unchanged
    client.post(f"/plans/{new_id}/discard", headers=AUTH)
    assert client.get(f"/plans/{pid}", headers=AUTH).json()["status"] == "current"
    assert client.get(f"/plans/{new_id}", headers=AUTH).json()["status"] == "discarded"

    # accept a fresh proposal: new version, old one superseded
    events = chat(client, pid, "Ich will mit mindestens 40 % ankommen")  # acceptance 7
    proposal = next(d for e, d in events if e == "proposal")
    accepted = client.post(f"/plans/{proposal['proposed_plan_id']}/accept", headers=AUTH).json()
    assert accepted["status"] == "current" and accepted["version"] > plan["version"]
    assert accepted["arrival_soc_percent"] >= 40 - 0.5
    assert client.get(f"/plans/{pid}", headers=AUTH).json()["status"] == "superseded"
    versions = client.get(f"/plans/{accepted['id']}/versions", headers=AUTH).json()
    assert len(versions) >= 3

    convo = client.get(f"/assistant/conversations/{accepted['id']}", headers=AUTH).json()
    assert [m["role"] for m in convo] == ["user", "assistant", "user", "assistant"]

    link = client.get(f"/maps-link/{accepted['id']}", headers=AUTH).json()
    assert link["links"][0]["url"].startswith("https://www.google.com/maps/dir/?api=1")


def test_impossible_request_is_refused_with_numbers(client: TestClient) -> None:  # acceptance 8
    plan = client.post("/plans", json={"destination": {"query": "Zagreb"}}, headers=AUTH).json()
    events = chat(client, plan["id"], "Wien nach Lissabon ohne Ladestopp")
    done = next(d for e, d in events if e == "done")
    assert "nicht" in done["text"] and "km" in done["text"] and "%" in done["text"]
    assert not any(e == "proposal" for e, _ in events)


def test_live_mode_banner_and_replan(client: TestClient) -> None:  # acceptance 12
    plan = client.post(
        "/plans",
        json={"origin": {"query": "Wien"}, "destination": {"query": "München"}, "start_soc_percent": 80},
        headers=AUTH,
    ).json()
    pid = plan["id"]
    client.post(f"/plans/{pid}/activate", headers=AUTH)
    # put the mock car about 100 km along the route, 7 points below the forecast there
    target_km = 100
    point = next(f for f in plan["forecast"] if f["km"] >= target_km)
    from app.geo import cumulative_km, decode_polyline, point_at_km

    route = decode_polyline(plan["polyline"])
    cum = cumulative_km(route)
    lat, lon = point_at_km(route, point["km"] * cum[-1] / plan["total_distance_km"], cum)
    client.post(
        "/dev/mock-vehicle", json={"soc_percent": point["soc_percent"] - 7, "lat": lat, "lon": lon}, headers=AUTH
    )
    live = client.get(f"/plans/{pid}/live", headers=AUTH).json()
    codes = [a["code"] for a in live["alerts"]]
    assert "soc_below_forecast" in codes
    assert any("schneller als geplant" in a["message"] for a in live["alerts"])
    replanned = client.post(f"/plans/{pid}/replan", json={"from_current_position": True}, headers=AUTH).json()
    assert replanned["feasible"]
    assert abs(replanned["origin"]["lat"] - lat) < 1e-4 and abs(replanned["origin"]["lon"] - lon) < 1e-4
    assert replanned["start_soc_percent"] == pytest.approx(point["soc_percent"] - 7, abs=0.1)
    assert replanned["active"] is True


def test_chargers_endpoints(client: TestClient) -> None:
    found = client.get("/chargers", params={"bbox": "46.9,15.3,47.2,15.8"}, headers=AUTH).json()
    names = [c["charger"]["name"] for c in found]
    assert "Energie Steiermark Graz West" in names
    assert not any("CHAdeMO" in n for n in names)  # incompatible station hidden
    unknown = next(c for c in found if c["charger"]["name"] == "Ladepunkt Graz Messe")
    assert unknown["charger"]["compatible"] is False  # shown grey, not used for routing
    detail = client.get(f"/chargers/{found[0]['charger']['id']}", headers=AUTH).json()
    assert "amenities" in detail and "availability" in detail
    plan = client.post(
        "/plans",
        json={"origin": {"query": "Wien"}, "destination": {"query": "München"}, "start_soc_percent": 30},
        headers=AUTH,
    ).json()
    along = client.get("/chargers/along", params={"plan_id": plan["id"], "leg": 1}, headers=AUTH).json()
    assert along
    assert client.get("/providers/status", headers=AUTH).json()


def test_pin_and_exclude_endpoints(client: TestClient) -> None:  # acceptance 9
    plan = client.post(
        "/plans",
        json={"origin": {"query": "Wien"}, "destination": {"query": "München"}, "start_soc_percent": 30},
        headers=AUTH,
    ).json()
    stops = [s for s in plan["stops"] if s["kind"] == "charge"]
    pinned = client.post(f"/plans/{plan['id']}/stops/{stops[-1]['index']}/pin", headers=AUTH).json()
    assert any(s["pinned"] for s in pinned["stops"])
    replanned = client.post(f"/plans/{pinned['id']}/replan", json={"from_current_position": False}, headers=AUTH).json()
    assert any(s["pinned"] and s["charger"]["id"] == stops[-1]["charger"]["id"] for s in replanned["stops"])
    other = [s for s in replanned["stops"] if s["kind"] == "charge" and not s["pinned"]]
    if other:
        cid = other[0]["charger"]["id"]
        ex = client.post(f"/plans/{replanned['id']}/chargers/{cid}/exclude", headers=AUTH).json()
        assert all(s["charger"] is None or s["charger"]["id"] != cid for s in ex["stops"])


def test_assistant_without_llm_keeps_app_usable(client: TestClient) -> None:
    client.app.state.ctx.llm = None  # type: ignore[attr-defined]
    events = chat(client, None, "Hallo")
    assert events[-1][0] == "error"
    assert client.post("/plans", json={"destination": {"query": "Graz"}}, headers=AUTH).json()["feasible"]
