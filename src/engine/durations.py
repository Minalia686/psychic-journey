"""Parse duration strings from manifests and conditions (e.g. ``7d``, ``12h``)."""

from __future__ import annotations

import re
from datetime import timedelta

_DURATION_RE = re.compile(r"^(\d+)([hdw])$")


def parse_duration(value: str) -> timedelta:
    """Convert a duration string such as ``1d`` or ``12h`` into a ``timedelta``."""
    match = _DURATION_RE.match(value)
    if not match:
        raise ValueError(f"duration must look like '1d', '12h' or '2w'; got {value!r}")
    amount = int(match.group(1))
    unit = match.group(2)
    if unit == "h":
        return timedelta(hours=amount)
    if unit == "d":
        return timedelta(days=amount)
    if unit == "w":
        return timedelta(weeks=amount)
    raise ValueError(f"unsupported duration unit: {unit!r}")


def duration_hours(value: str) -> float:
    return parse_duration(value).total_seconds() / 3600.0
