"""Read-only agent tools over SQLite, the vector index and the context logs."""
from __future__ import annotations

import json
from collections import Counter

from langchain_core.tools import tool

from .events import build_sightings

SEVERITY = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
LIMIT = 20


def _out(items: list, **extra) -> str:
    return json.dumps({"total": len(items), "items": items[:LIMIT], **extra}, default=str)


def build_tools(repository, dataset_getter, vector_index=None) -> list:
    """dataset_getter returns the current Dataset, so a refresh is picked up."""

    @tool
    def search_footage(query: str, date: str | None = None, zone: str | None = None,
                       object_type: str | None = None) -> str:
        """Find observations by meaning. Use for what/where/describe questions, never for counting.
        date is YYYY-MM-DD. object_type: person, truck, car, two-wheeler, animal, smoke, fire or gate."""
        if vector_index is not None and vector_index.namespace:
            try:
                return _out(vector_index.search(query, date=date, zone=zone, object_type=object_type), source="pinecone")
            except Exception as error:
                print(f"Vector search failed: {type(error).__name__}: {str(error)[:200]}")
        words = {w.strip(".,?!").lower().rstrip("s") for w in query.split() if len(w) > 3}
        rows = repository.frames(day=date, object_type=object_type or "All", limit=5000)
        seen, hits = set(), []
        for row in rows:
            key = (row["event_date"], row["zone"], row["description"])
            text = row["description"].lower()
            if key in seen or (zone and row["zone"] != zone) or (not object_type and not any(w in text for w in words)):
                continue
            seen.add(key)
            hits.append({"date": row["event_date"], "zone": row["zone"], "description": row["description"],
                         "first_time": row["timestamp"][11:19], "frame_id": row["frame_id"]})
        return _out(hits, source="keyword fallback")

    @tool
    def get_sightings(subject: str, date: str | None = None, zone: str | None = None) -> str:
        """Count or time presences. Use for how many times, when was it seen, did it enter.
        subject is an object type (truck, person...) or a known name such as F150.
        A sighting is NOT an entry unless movement is 'entered'."""
        data = dataset_getter()
        rows = build_sightings(data.frames, subject, data.context.get("known_list.txt", ()), zone=zone)
        rows = [r for r in rows if not date or r["start"].startswith(date)]
        for r in rows:
            r["frame_ids"] = r["frame_ids"][:3]
        return _out(rows, per_day=Counter(r["start"][:10] for r in rows))

    @tool
    def get_alerts(date: str | None = None, level: str = "All") -> str:
        """Rule-based alerts, most severe first. level: All, HIGH, MEDIUM or LOW."""
        rows = sorted(repository.alerts(day=date, level=level),
                      key=lambda a: (SEVERITY.get(a["level"], 3), a["timestamp"]))
        keys = ("timestamp", "level", "rule_id", "title", "zone", "reason", "recommendation", "needs_review")
        return _out([{k: a[k] for k in keys} for a in rows])

    @tool
    def get_object_summary(date: str | None = None, zone: str | None = None) -> str:
        """Frame observations and grouped sightings by object type; observations are not unique objects."""
        data = dataset_getter()
        frame_counts = repository.object_counts(date, zone)
        sightings = {}
        for object_type in frame_counts:
            rows = build_sightings(data.frames, object_type, data.context.get("known_list.txt", ()), zone=zone)
            sightings[object_type] = sum(not date or row["start"].startswith(date) for row in rows)
        return json.dumps({"frame_observations": frame_counts, "sightings": sightings})

    @tool
    def search_site_logs(query: str = "", date: str | None = None, source: str | None = None) -> str:
        """Search access, patrol, weather, visit, maintenance, operator and known-list logs.
        source is a file name such as access_log.txt. An empty query returns all matching rows."""
        words = [w.strip(".,?!").lower() for w in query.split() if len(w) > 2]
        hits = []
        for name, rows in dataset_getter().context.items():
            if source and name != source:
                continue
            for row in rows:
                text = " | ".join(f"{k}: {v}" for k, v in row.items())
                stamp = next((str(v)[:10] for k, v in row.items() if "time" in k.lower() or "date" in k.lower()), "")
                if date and stamp and stamp != date:
                    continue
                score = sum(w in text.lower() for w in words)
                if score or not words:
                    hits.append((score, {"source": name, "record": text[:500]}))
        hits.sort(key=lambda item: -item[0])
        return _out([h for _, h in hits])

    @tool
    def get_fleet_status(date: str | None = None) -> str:
        """Drone samples, minimum battery and unmatched telemetry. Faults appear in get_alerts."""
        return json.dumps(repository.telemetry_health(date), default=str)

    return [search_footage, get_sightings, get_alerts, get_object_summary, search_site_logs, get_fleet_status]
