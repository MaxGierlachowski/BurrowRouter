"""Mock EV routing on a tiny road graph with a greedy charging stop strategy.

It mimics what TomTom Long Distance EV Routing returns (legs with charging stops,
arrival and target charge per stop) so the planner can be developed without keys.
Unknown city pairs fall back to a straight line with a detour factor.
"""

import heapq
from dataclasses import dataclass

from app.geo import Point, cumulative_km, haversine_km, project
from app.models import Charger
from app.providers.chargers.mock import MockChargers
from app.providers.fixtures import load
from app.providers.routing.base import LegRequest, RoutedLeg, RoutedStop, RoutingError
from app.vehicle_profile import VehicleProfile

DETOUR_SPEED_KMH = 40
SNAP_KM = 35  # max distance from an endpoint to the nearest graph node


@dataclass
class Segment:
    a: Point
    b: Point
    km: float
    speed: float


class MockRouting:
    name = "mock_routing"

    def __init__(self, profile: VehicleProfile):
        self.profile = profile
        graph = load("road_graph")
        self.factor: float = graph["road_factor"]
        self.nodes: dict[str, Point] = {k: (v[0], v[1]) for k, v in graph["nodes"].items()}
        self.adj: dict[str, list[tuple[str, float]]] = {k: [] for k in self.nodes}
        for a, b, speed in graph["edges"]:
            self.adj[a].append((b, speed))
            self.adj[b].append((a, speed))
        self.chargers = MockChargers()

    # ---------- geometry ----------

    def _nearest(self, p: Point) -> tuple[str, float]:
        return min(((k, haversine_km(p, v)) for k, v in self.nodes.items()), key=lambda x: x[1])

    def _path(self, start: str, goal: str) -> list[tuple[str, float]] | None:
        """Dijkstra by travel time. Returns [(node, speed_of_edge_into_node)]."""
        queue: list[tuple[float, str]] = [(0.0, start)]
        best = {start: 0.0}
        prev: dict[str, tuple[str, float]] = {}
        while queue:
            t, node = heapq.heappop(queue)
            if node == goal:
                break
            if t > best[node]:
                continue
            for nxt, speed in self.adj[node]:
                nt = t + haversine_km(self.nodes[node], self.nodes[nxt]) / speed
                if nt < best.get(nxt, float("inf")):
                    best[nxt] = nt
                    prev[nxt] = (node, speed)
                    heapq.heappush(queue, (nt, nxt))
        if goal not in best:
            return None
        path = [(goal, prev[goal][1] if goal in prev else 50.0)]
        while path[-1][0] != start:
            node = prev[path[-1][0]][0]
            path.append((node, prev[node][1] if node in prev else 50.0))
        return list(reversed(path))

    def _segments(self, origin: Point, destination: Point) -> list[Segment]:
        start, d_start = self._nearest(origin)
        goal, d_goal = self._nearest(destination)
        path = self._path(start, goal) if d_start < SNAP_KM and d_goal < SNAP_KM else None
        if path is None or haversine_km(origin, destination) < 3:
            return _densify([(origin, 0.0), (destination, 90.0)], factor=1.3)
        stops: list[tuple[Point, float]] = [(origin, 0.0)]
        stops += [(self.nodes[n], speed) for n, speed in path]
        stops.append((destination, 50.0))
        return _densify(stops, factor=self.factor)

    # ---------- energy ----------

    def _energy(self, seg: Segment, req: LegRequest) -> float:
        return self.profile.consumption_at(seg.speed * req.speed_factor, req.temp_c) * seg.km / 100

    def _minutes(self, seg: Segment, req: LegRequest) -> float:
        return seg.km / (seg.speed * req.speed_factor) * 60

    # ---------- public API ----------

    async def drive_leg(self, req: LegRequest) -> RoutedLeg:
        segs = self._segments(req.origin, req.destination)
        energy = sum(self._energy(s, req) for s in segs)
        return RoutedLeg(
            points=_points(segs),
            distance_km=sum(s.km for s in segs),
            drive_minutes=sum(self._minutes(s, req) for s in segs),
            arrival_kwh=req.start_kwh - energy,
            consumption_kwh=energy,
            stops=[],
        )

    async def plan_leg(self, req: LegRequest) -> RoutedLeg:
        segs = self._segments(req.origin, req.destination)
        points = _points(segs)
        cum = cumulative_km(points)
        # cumulative energy and time at each point
        e_cum, t_cum, r_cum = [0.0], [0.0], [0.0]
        for s in segs:
            e_cum.append(e_cum[-1] + self._energy(s, req))
            t_cum.append(t_cum[-1] + self._minutes(s, req))
            r_cum.append(r_cum[-1] + s.km)
        total_e = e_cum[-1]

        def at(km: float, series: list[float]) -> float:
            for i in range(1, len(cum)):
                if cum[i] >= km:
                    frac = 0 if cum[i] == cum[i - 1] else (km - cum[i - 1]) / (cum[i] - cum[i - 1])
                    return series[i - 1] + frac * (series[i] - series[i - 1])
            return series[-1]

        candidates = self._candidates(points, cum, req)
        stops: list[RoutedStop] = []
        pos_km, kwh, last_off, extra_km, extra_min = 0.0, req.start_kwh, 0.0, 0.0, 0.0
        charged = 0.0
        for _ in range(40):
            remaining = total_e - at(pos_km, e_cum) + self._detour_energy(last_off, req)
            if kwh - remaining >= req.min_kwh_at_destination - 1e-6:
                break
            reachable = []
            for km, off, ch, kw in candidates:
                if km <= pos_km + 1:
                    continue
                need = (
                    at(km, e_cum)
                    - at(pos_km, e_cum)
                    + self._detour_energy(last_off, req)
                    + self._detour_energy(off, req)
                )
                if need <= kwh - req.min_kwh_at_stop:
                    reachable.append((km, off, ch, kw, need))
            if not reachable:
                ahead = [c for c in candidates if c[0] > pos_km + 1]
                code = "soc_too_low" if not stops and ahead else "unreachable"
                raise RoutingError(
                    code, _gap_message(code, at(pos_km, r_cum), r_cum[-1]), {"at_km": round(at(pos_km, r_cum))}
                )
            farthest = max(r[0] for r in reachable)
            km, off, ch, kw, need = max((r for r in reachable if r[0] >= farthest - 60), key=lambda r: (r[3], r[0]))
            arrival = kwh - need
            to_dest = total_e - at(km, e_cum) + self._detour_energy(off, req) + req.min_kwh_at_destination + 1.0
            departure = max(arrival, min(req.max_charge_kwh, to_dest))
            minutes = self.profile.charge_minutes(
                self.profile.kwh_to_soc(arrival), self.profile.kwh_to_soc(departure), kw
            )
            stops.append(
                RoutedStop(
                    lat=ch.lat,
                    lon=ch.lon,
                    name=ch.name,
                    operator=ch.operator,
                    provider_id=ch.id,
                    power_kw=kw,
                    connector_type="CCS2",
                    arrival_kwh=arrival,
                    departure_kwh=departure,
                    charge_minutes=minutes,
                    km_from_leg_start=at(km, r_cum) + extra_km + off,
                    drive_minutes_from_leg_start=at(km, t_cum) + extra_min + off / DETOUR_SPEED_KMH * 60,
                )
            )
            extra_km += 2 * off
            extra_min += 2 * off / DETOUR_SPEED_KMH * 60
            charged += departure - arrival
            pos_km, kwh, last_off = km, departure, off
        else:
            raise RoutingError("unreachable", "Keine machbare Ladestrategie gefunden.")

        arrival_kwh = kwh - (total_e - at(pos_km, e_cum) + self._detour_energy(last_off, req))
        return RoutedLeg(
            points=points,
            distance_km=r_cum[-1] + extra_km,
            drive_minutes=t_cum[-1] + extra_min,
            arrival_kwh=arrival_kwh,
            consumption_kwh=req.start_kwh + charged - arrival_kwh,
            stops=stops,
        )

    def _detour_energy(self, off_km: float, req: LegRequest) -> float:
        """Energy for driving off_km one way between the route and a charger."""
        return self.profile.consumption_at(DETOUR_SPEED_KMH, req.temp_c) * off_km / 100

    def _candidates(
        self, points: list[Point], cum: list[float], req: LegRequest
    ) -> list[tuple[float, float, Charger, float]]:
        result = []
        avoided = {o.lower() for o in req.avoided_operators}
        for ch in self.chargers.all():
            kw = ch.dc_kw()
            if kw < req.min_charger_kw or (ch.operator or "").lower() in avoided:
                continue
            if ch.id in req.excluded_ids or any(haversine_km((ch.lat, ch.lon), p) < 0.1 for p in req.excluded_points):
                continue
            proj = project((ch.lat, ch.lon), points, cum)
            if proj.off_route_km <= 3:
                result.append((proj.km_along, proj.off_route_km, ch, min(kw, self.profile.max_dc_kw)))
        return sorted(result, key=lambda r: r[0])


def _densify(stops: list[tuple[Point, float]], factor: float, step_km: float = 2.0) -> list[Segment]:
    segs: list[Segment] = []
    for (a, _), (b, speed) in zip(stops, stops[1:]):
        dist = haversine_km(a, b)
        n = max(1, int(dist / step_km))
        for i in range(n):
            p = (a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n)
            q = (a[0] + (b[0] - a[0]) * (i + 1) / n, a[1] + (b[1] - a[1]) * (i + 1) / n)
            segs.append(Segment(p, q, haversine_km(p, q) * factor, speed))
    return segs


def _points(segs: list[Segment]) -> list[Point]:
    return [segs[0].a, *[s.b for s in segs]] if segs else []


def _gap_message(code: str, at_km: float, total_km: float) -> str:
    if at_km == 0 and code == "unreachable":
        return f"Entlang der {total_km:.0f} km langen Route ist kein passender Schnelllader in Reichweite bekannt."
    if code == "soc_too_low":
        return "Mit dem aktuellen Akkustand ist kein passender Schnelllader erreichbar."
    return f"Nach km {at_km:.0f} von {total_km:.0f} ist der nächste passende Schnelllader nicht erreichbar."
