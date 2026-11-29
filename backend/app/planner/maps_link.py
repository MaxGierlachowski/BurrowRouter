"""Google Maps Directions URLs (Maps URLs API) with stops as waypoints, split into parts."""

from urllib.parse import quote

from app.models import MapsLink, Plan


def _coord(lat: float, lon: float) -> str:
    return f"{lat:.6f},{lon:.6f}"


def maps_links(plan: Plan, max_waypoints: int) -> list[MapsLink]:
    """One link per part. Each part has at most max_waypoints waypoints; the next part
    starts where the previous one ended."""
    if not plan.origin or not plan.destination:
        return []
    points = [_coord(plan.origin.lat, plan.origin.lon)]
    names = [plan.origin.name]
    for stop in plan.stops:
        points.append(_coord(stop.lat, stop.lon))
        names.append(stop.name)
    points.append(_coord(plan.destination.lat, plan.destination.lon))
    names.append(plan.destination.name)

    chunk = max_waypoints + 1  # segments per part: waypoints + final destination
    parts: list[tuple[int, int]] = []
    start = 0
    while start < len(points) - 1:
        end = min(start + chunk, len(points) - 1)
        parts.append((start, end))
        start = end
    links = []
    for n, (a, b) in enumerate(parts, 1):
        url = "https://www.google.com/maps/dir/?api=1&travelmode=driving"
        # the first part starts at the device location if it is the car's position
        url += "&origin=" + quote(points[a], safe="")
        url += "&destination=" + quote(points[b], safe="")
        waypoints = points[a + 1 : b]
        if waypoints:
            url += "&waypoints=" + quote("|".join(waypoints), safe="")
        label = f"Teil {n} von {len(parts)}: {names[a]} → {names[b]}" if len(parts) > 1 else f"{names[a]} → {names[b]}"
        links.append(MapsLink(url=url, part=n, parts=len(parts), label=label, waypoints=names[a + 1 : b]))
    return links


def next_stop_link(plan: Plan, from_index: int = 0) -> MapsLink | None:
    target = plan.stops[from_index] if from_index < len(plan.stops) else plan.destination
    if target is None:
        return None
    url = "https://www.google.com/maps/dir/?api=1&travelmode=driving&dir_action=navigate&destination=" + quote(
        _coord(target.lat, target.lon), safe=""
    )
    return MapsLink(url=url, part=1, parts=1, label=f"Navigation zu {target.name}", waypoints=[])
