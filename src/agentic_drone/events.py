from __future__ import annotations

import re
from datetime import timedelta

from .models import Frame

SIGHTING_GAP = timedelta(seconds=300)


def build_sightings(frames: tuple[Frame, ...] | list[Frame], subject: str,
                    known_list: tuple[dict, ...] | list[dict] = (), zone: str | None = None,
                    gap: timedelta = SIGHTING_GAP) -> list[dict]:
    """Group matching observations into sightings; sightings do not imply entry."""
    term = subject.strip().lower()
    aliases = {term}
    for row in known_list:
        values = {str(k).lower(): str(v) for k, v in row.items()}
        candidates = [values.get("description", ""), *values.get("aliases", "").split(";")]
        if any(term and term in candidate.lower() for candidate in candidates):
            aliases.update(c.lower().strip() for c in candidates if c.strip())
    selected = []
    for frame in sorted(frames, key=lambda item: item.timestamp):
        if zone and frame.zone.lower() != zone.lower():
            continue
        text = frame.description.lower()
        if term in frame.objects or any(re.search(r"\b" + re.escape(alias) + r"\b", text) for alias in aliases if len(alias) > 1):
            selected.append(frame)
    groups: list[list[Frame]] = []
    for frame in selected:
        if groups and frame.timestamp - groups[-1][-1].timestamp <= gap:
            groups[-1].append(frame)
        else:
            groups.append([frame])
    result = []
    for group in groups:
        descriptions = [f.description for f in group]
        entered = any(re.search(r"\b(?:enter(?:ing|ed)?|driving in|arriv(?:e|ing|ed))\b", d, re.I) for d in descriptions)
        result.append({"subject": subject, "start": group[0].timestamp.isoformat(), "end": group[-1].timestamp.isoformat(),
                       "zones": sorted({f.zone for f in group}), "frame_count": len(group),
                       "description": descriptions[0], "movement": "entered" if entered else "present",
                       "frame_ids": [f.frame_id for f in group]})
    return result
