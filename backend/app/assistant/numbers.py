"""Check that numbers in an answer come from tool results ("keine erfundenen Zahlen")."""

import re

UNIT_NUMBER = re.compile(r"([+-]?\d+(?:[.,]\d+)?)\s*(%|km\b|min\b|kWh\b|kW\b)")
ANY_NUMBER = re.compile(r"[+-]?\d+(?:\.\d+)?")


def numbers_with_units(text: str) -> list[tuple[float, str]]:
    return [(float(m.group(1).replace(",", ".")), m.group(2)) for m in UNIT_NUMBER.finditer(text)]


def unsupported_numbers(text: str, sources: list[str], tolerance: float = 1.0) -> list[str]:
    """Numbers with a unit in `text` that appear in none of the source texts (± rounding tolerance)."""
    known = [abs(float(n)) for src in sources for n in ANY_NUMBER.findall(src)]
    missing = []
    for value, unit in numbers_with_units(text):
        if not any(abs(abs(value) - k) <= tolerance for k in known):
            missing.append(f"{value:g} {unit}")
    return missing
