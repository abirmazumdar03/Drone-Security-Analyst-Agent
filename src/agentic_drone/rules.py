from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import datetime, timedelta

from .detection import event_facts, person_signature
from .models import Alert, Drone, Frame, Telemetry

RULES_VERSION = "2026.12.15"


def _night(timestamp) -> bool:
    return timestamp.hour >= 22 or timestamp.hour < 6


def _key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:20]


def _episodes(frames: list[Frame], signature, max_gap: timedelta = timedelta(seconds=15)) -> list[list[Frame]]:
    by_signature: dict[object, list[list[Frame]]] = defaultdict(list)
    for frame in sorted(frames, key=lambda item: item.timestamp):
        key = signature(frame)
        groups = by_signature[key]
        if groups and frame.timestamp - groups[-1][-1].timestamp <= max_gap:
            groups[-1].append(frame)
            continue
        groups.append([frame])
    return sorted((group for groups in by_signature.values() for group in groups), key=lambda group: group[0].timestamp)


def _parse_datetime(value: str):
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None


def _has_open_badge_session(frame: Frame, rows) -> bool:
    for row in rows:
        values = {str(key).lower(): str(value).strip() for key, value in row.items()}
        if "storage" not in values.get("door", "").lower():
            continue
        if values.get("result", "").lower() not in {"granted", "accepted", "approved"}:
            continue
        start = _parse_datetime(values.get("session_start", "") or values.get("timestamp", ""))
        end = _parse_datetime(values.get("session_end", ""))
        if start and end and start <= frame.timestamp <= end:
            return True
    return False


def _known_or_scheduled_vehicle(frame: Frame, context) -> bool:
    description = frame.description.lower()
    for row in (context or {}).get("known_list.txt", ()):
        if str(row.get("record_type", "")).lower() != "vehicle":
            continue
        phrases = [str(row.get("description", ""))]
        phrases.extend(str(row.get("aliases", "")).split(";"))
        if any(phrase.strip().lower() and phrase.strip().lower() in description for phrase in phrases):
            return True
    for row in (context or {}).get("visit_schedule.txt", ()):
        values = {str(key).lower(): str(value) for key, value in row.items()}
        expected = values.get("expected_vehicle", "").strip().lower()
        start = _parse_datetime(values.get("start_timestamp", ""))
        end = _parse_datetime(values.get("end_timestamp", ""))
        if expected and expected != "none" and start and end and start <= frame.timestamp <= end and expected in description:
            return True
    return False


def build_alerts(frames: tuple[Frame, ...], telemetry: tuple[Telemetry, ...], drones: tuple[Drone, ...], context=None) -> tuple[Alert, ...]:
    alerts: list[Alert] = []
    fact_map = {frame.frame_id: event_facts(frame) for frame in frames}

    def add(rule_id: str, level: str, title: str, reason: str, recommendation: str,
            episode: list[Frame], *, review: bool = False, dispatch_drone_id: str | None = None) -> None:
        first, last = episode[0], episode[-1]
        conf = min(frame.confidence for frame in episode)
        alerts.append(Alert(
            rule_id=rule_id, level=level, title=title, reason=reason, recommendation=recommendation,
            timestamp=first.timestamp, end_timestamp=last.timestamp, zone=first.zone, confidence=conf,
            frame_ids=tuple(frame.frame_id for frame in episode),
            incident_key=f"{rule_id}:{_key(first.frame_id + ':' + first.zone)}",
            needs_review=review or conf < 0.60, dispatch_drone_id=dispatch_drone_id,
        ))

    by_rule: dict[str, list[Frame]] = defaultdict(list)
    for frame in frames:
        facts = fact_map[frame.frame_id]
        if facts["smoke_or_fire"]:
            by_rule["fire"].append(frame)
        if facts["fence_crossing"]:
            by_rule["fence"].append(frame)
        if facts["storage_presence"]:
            by_rule["storage"].append(frame)
        if facts["gate_open"] and not facts["person"] and not facts["vehicle"]:
            by_rule["gate"].append(frame)
        if facts["vehicle"] and _night(frame.timestamp) and not _known_or_scheduled_vehicle(frame, context):
            by_rule["unknown_vehicle"].append(frame)
        if facts["person"] and _night(frame.timestamp):
            by_rule["loitering"].append(frame)

    for episode in _episodes(by_rule["fire"], lambda f: (f.zone, "fire"), max_gap=timedelta(minutes=5)):
        description = episode[0].description
        add("FIRE_SMOKE", "HIGH", "Smoke or fire detected", description,
            "Dispatch a site responder to verify the source and use the fire response procedure.", episode)
    for episode in _episodes(by_rule["fence"], lambda f: (f.zone, "fence intrusion")):
        add("FENCE_BREACH", "HIGH", "Person crossing the perimeter", episode[0].description,
            "Notify security and inspect the back fence immediately.", episode)
    access_log = (context or {}).get("access_log.txt", ())
    for episode in _episodes(by_rule["storage"], lambda f: (f.zone, person_signature(f.description))):
        if any(_has_open_badge_session(frame, access_log) for frame in episode):
            continue
        if access_log:
            add("RESTRICTED_ENTRY", "HIGH", "Unbadged restricted storage access attempt",
                f"{episode[0].description} No open badge session was present during the observed access attempt.",
                "Notify security, preserve the access-control record, and inspect the restricted storage door.", episode)
        else:
            # Without the access-control source, a frame alone cannot establish authorization.
            add("RESTRICTED_ENTRY", "MEDIUM", "Verify restricted storage access", episode[0].description,
                "Check the access-control log and contact the site operator before classifying this visit.",
                episode, review=True)
    for episode in _episodes(by_rule["gate"], lambda f: (f.zone, "unattended open gate"), max_gap=timedelta(minutes=10)):
        if (episode[-1].timestamp - episode[0].timestamp).total_seconds() >= 10:
            add("GATE_OPEN", "MEDIUM", "Unattended gate left open", episode[0].description,
                "Ask security to close the gate and verify the entry area.", episode)
    for episode in _episodes(by_rule["unknown_vehicle"], lambda f: (f.zone, person_signature(f.description))):
        add("UNKNOWN_VEHICLE", "MEDIUM", "Unmarked vehicle observed at night", episode[0].description,
            "Check the visitor and delivery schedule, then ask security to verify the vehicle.", episode,
            review=True)
    # Identity cannot be established from text descriptions; group by zone.
    for episode in _episodes(by_rule["loitering"], lambda f: f.zone):
        if (episode[-1].timestamp - episode[0].timestamp).total_seconds() > 120:
            add("LOITERING", "HIGH", "Person loitering at night", episode[0].description,
                "Keep the drone at a safe distance and ask security to check the area.", episode)

    by_telemetry: dict[tuple[str, str], list[Telemetry]] = defaultdict(list)
    for item in telemetry:
        if item.flight_status.lower() == "fault" or (item.motor_vibration_mm_s is not None and item.motor_vibration_mm_s > 6):
            by_telemetry[(item.drone_id, item.patrol_id)].append(item)
    for (drone_id, patrol_id), rows in by_telemetry.items():
        rows.sort(key=lambda row: row.timestamp)
        # A second record in the same patrol is the same hardware incident.
        first = rows[0]
        healthy = [d for d in drones if d.drone_id != drone_id]
        backup = next((d.drone_id for d in healthy if d.role.lower() == "secondary"), healthy[0].drone_id if healthy else None)
        frame = next((f for f in frames if f.frame_id == first.frame_id), None)
        zone = first.zone
        frame_ids = tuple(r.frame_id for r in rows if r.frame_id)
        alert = Alert(
            rule_id="DRONE_FAULT", level="MEDIUM", title=f"Drone {drone_id} fault detected",
            reason=f"{drone_id} reported status '{first.flight_status}' and motor vibration {first.motor_vibration_mm_s or 0:.1f} mm/s.",
            recommendation=f"Dispatch backup {backup} if available; inspect {drone_id} before its next flight." if backup else f"Ground {drone_id} and arrange maintenance; no backup drone is configured.",
            timestamp=first.timestamp, end_timestamp=rows[-1].timestamp, zone=zone,
            confidence=frame.confidence if frame else 1.0, frame_ids=frame_ids,
            incident_key=f"DRONE_FAULT:{_key(drone_id + ':' + patrol_id)}", dispatch_drone_id=backup,
        )
        alerts.append(alert)

    low_battery_flights: set[tuple[str, str]] = set()
    for item in telemetry:
        if item.battery_pct is not None and item.battery_pct <= 30 and item.flight_status.lower() == "returning_low_battery":
            flight_key = (item.drone_id, item.patrol_id)
            if flight_key in low_battery_flights:
                continue
            low_battery_flights.add(flight_key)
            frame = next((f for f in frames if f.frame_id == item.frame_id), None)
            alerts.append(Alert(
                rule_id="LOW_BATTERY", level="LOW", title=f"Drone {item.drone_id} returned at low battery",
                reason=f"Battery reached {item.battery_pct:.1f}% during flight {item.patrol_id}.",
                recommendation="Confirm the drone docked and allow the configured recharge interval before redeployment.",
                timestamp=item.timestamp, end_timestamp=item.timestamp, zone=item.zone,
                confidence=frame.confidence if frame else 1.0, frame_ids=(item.frame_id,) if item.frame_id else (),
                incident_key=f"LOW_BATTERY:{_key(item.drone_id + ':' + item.patrol_id)}",
            ))

    # Weather-related cancellations are grouped into one incident per continuous spell.
    # The cancellation row must state its cause; a missing patrol alone is not proof of weather.
    cancelled_by_cause: dict[str, list[tuple[datetime, str]]] = defaultdict(list)
    patrol_rows = (context or {}).get("patrol_log.txt", ())
    weather_by_hour: dict[datetime, dict[str, str]] = {}
    for row in (context or {}).get("weather.txt", ()):
        values = {str(key).lower(): str(value).strip() for key, value in row.items()}
        timestamp = _parse_datetime(values.get("timestamp", ""))
        if timestamp:
            weather_by_hour[timestamp.replace(minute=0, second=0, microsecond=0)] = values
    for row in patrol_rows:
        values = {str(key).lower(): str(value) for key, value in row.items()}
        combined = " ".join(values.values()).lower()
        if not any(term in combined for term in ("cancelled", "canceled", "missed")):
            continue
        cause = next((term for term in ("rain", "fog", "wind", "storm", "lightning") if term in combined), None)
        if not cause:
            continue
        time_value = next((value for key, value in values.items() if "time" in key or "date" in key), "")
        timestamp = _parse_datetime(time_value)
        if not timestamp:
            continue
        weather = weather_by_hour.get(timestamp.replace(minute=0, second=0, microsecond=0))
        if weather_by_hour and (not weather or weather.get("flight_allowed", "").lower() not in {"false", "no", "0"}):
            continue
        if weather:
            weather_cause = next((term for term in ("rain", "fog", "wind", "storm", "lightning") if term in weather.get("condition", "").lower()), None)
            if weather_cause and weather_cause != cause:
                continue
        patrol_id = next((value for key, value in values.items() if "patrol" in key), "scheduled patrol")
        cancelled_by_cause[cause].append((timestamp, patrol_id))
    for cause, rows in cancelled_by_cause.items():
        rows.sort(key=lambda row: row[0])
        spells: list[list[tuple[datetime, str]]] = []
        for row in rows:
            if spells and row[0] - spells[-1][-1][0] <= timedelta(hours=2):
                spells[-1].append(row)
            else:
                spells.append([row])
        for spell in spells:
            first, last = spell[0], spell[-1]
            alerts.append(Alert(
                rule_id="MISSED_PATROL", level="LOW", title="Patrol cancelled during weather",
                reason=f"{len(spell)} scheduled patrol(s) were cancelled during a {cause} spell ({first[1]} through {last[1]}).",
                recommendation="Notify the owner that aerial coverage was unavailable and resume patrols when conditions are safe.",
                timestamp=first[0], end_timestamp=last[0], zone="site", confidence=1.0, frame_ids=(),
                incident_key=f"MISSED_PATROL:{_key(cause + ':' + first[0].isoformat())}",
            ))

    # Stable order for rendering and persistence.
    alerts.sort(key=lambda alert: alert.timestamp)
    return tuple(alerts)

