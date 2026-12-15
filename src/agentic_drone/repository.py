from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .ingestion import Dataset
from .models import Alert, Frame


class SQLiteRepository:
    """Small indexed persistence layer; SQLite keeps the demo platform-neutral."""

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS frames (
                    frame_id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    event_date TEXT NOT NULL,
                    drone_id TEXT NOT NULL,
                    zone TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    description TEXT NOT NULL,
                    objects_json TEXT NOT NULL,
                    telemetry_json TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_frames_time ON frames(timestamp);
                CREATE INDEX IF NOT EXISTS idx_frames_date_zone ON frames(event_date, zone);
                CREATE INDEX IF NOT EXISTS idx_frames_drone ON frames(drone_id);
                CREATE TABLE IF NOT EXISTS frame_objects (
                    frame_id TEXT NOT NULL REFERENCES frames(frame_id) ON DELETE CASCADE,
                    object_type TEXT NOT NULL,
                    PRIMARY KEY (frame_id, object_type)
                );
                CREATE INDEX IF NOT EXISTS idx_frame_objects_type ON frame_objects(object_type, frame_id);
                CREATE TABLE IF NOT EXISTS telemetry (
                    id INTEGER PRIMARY KEY,
                    frame_id TEXT,
                    timestamp TEXT NOT NULL,
                    drone_id TEXT NOT NULL,
                    patrol_id TEXT NOT NULL,
                    battery_pct REAL,
                    flight_status TEXT NOT NULL,
                    motor_vibration_mm_s REAL,
                    wind_speed_mps REAL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_telemetry_time ON telemetry(timestamp);
                CREATE INDEX IF NOT EXISTS idx_telemetry_drone ON telemetry(drone_id);
                CREATE TABLE IF NOT EXISTS drones (
                    drone_id TEXT PRIMARY KEY,
                    role TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS alerts (
                    incident_key TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    end_timestamp TEXT NOT NULL,
                    event_date TEXT NOT NULL,
                    rule_id TEXT NOT NULL,
                    level TEXT NOT NULL,
                    title TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    recommendation TEXT NOT NULL,
                    zone TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    needs_review INTEGER NOT NULL,
                    dispatch_drone_id TEXT,
                    frame_ids_json TEXT NOT NULL,
                    notification_status TEXT NOT NULL DEFAULT 'not_configured'
                );
                CREATE INDEX IF NOT EXISTS idx_alerts_date ON alerts(event_date, timestamp);
                CREATE INDEX IF NOT EXISTS idx_alerts_level ON alerts(level);
                CREATE TABLE IF NOT EXISTS deliveries (
                    incident_key TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    status TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (incident_key, channel)
                );
            """)

    def sync(self, dataset: Dataset, alerts: tuple[Alert, ...], pipeline_version: str = "1") -> bool:
        """Replace the imported snapshot only when source content changed; retain alert delivery state."""
        with self._connect() as db:
            current = db.execute("SELECT value FROM metadata WHERE key='source_hash'").fetchone()
            effective_hash = f"{dataset.source_hash}:{pipeline_version}"
            if current and current["value"] == effective_hash:
                return False
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM frame_objects")
            db.execute("DELETE FROM frames")
            db.execute("DELETE FROM telemetry")
            db.execute("DELETE FROM drones")
            for frame in dataset.frames:
                db.execute("""INSERT INTO frames VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
                    frame.frame_id, frame.timestamp.isoformat(), frame.event_date, frame.drone_id,
                    frame.zone, frame.confidence, frame.description, json.dumps(frame.objects),
                    json.dumps(frame.telemetry.as_dict()) if frame.telemetry else None,
                ))
                db.executemany("INSERT INTO frame_objects(frame_id, object_type) VALUES (?, ?)",
                               ((frame.frame_id, object_type) for object_type in frame.objects))
            for item in dataset.telemetry:
                db.execute("""INSERT INTO telemetry
                    (frame_id, timestamp, drone_id, patrol_id, battery_pct, flight_status,
                     motor_vibration_mm_s, wind_speed_mps, payload_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
                    item.frame_id, item.timestamp.isoformat(), item.drone_id, item.patrol_id,
                    item.battery_pct, item.flight_status, item.motor_vibration_mm_s,
                    item.wind_speed_mps, json.dumps(item.as_dict()),
                ))
            for drone in dataset.drones:
                db.execute("INSERT INTO drones VALUES (?, ?, ?)", (
                    drone.drone_id, drone.role, json.dumps(drone.__dict__),
                ))
            incoming_keys = {alert.incident_key for alert in alerts}
            if incoming_keys:
                placeholders = ",".join("?" for _ in incoming_keys)
                db.execute(f"DELETE FROM alerts WHERE incident_key NOT IN ({placeholders})", tuple(incoming_keys))
            else:
                db.execute("DELETE FROM alerts")
            for alert in alerts:
                db.execute("""INSERT INTO alerts (
                    incident_key, timestamp, end_timestamp, event_date, rule_id, level, title,
                    reason, recommendation, zone, confidence, needs_review, dispatch_drone_id,
                    frame_ids_json, notification_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(incident_key) DO UPDATE SET
                    timestamp=excluded.timestamp, end_timestamp=excluded.end_timestamp,
                    event_date=excluded.event_date, rule_id=excluded.rule_id, level=excluded.level,
                    title=excluded.title, reason=excluded.reason, recommendation=excluded.recommendation,
                    zone=excluded.zone, confidence=excluded.confidence, needs_review=excluded.needs_review,
                    dispatch_drone_id=excluded.dispatch_drone_id, frame_ids_json=excluded.frame_ids_json""", (
                    alert.incident_key, alert.timestamp.isoformat(), alert.end_timestamp.isoformat(),
                    alert.timestamp.date().isoformat(), alert.rule_id, alert.level, alert.title, alert.reason,
                    alert.recommendation, alert.zone, alert.confidence, int(alert.needs_review),
                    alert.dispatch_drone_id, json.dumps(alert.frame_ids), alert.notification_status,
                ))
            db.execute("INSERT OR REPLACE INTO metadata(key, value) VALUES ('source_hash', ?)", (effective_hash,))
            db.execute("INSERT OR REPLACE INTO metadata(key, value) VALUES ('pipeline_version', ?)", (pipeline_version,))
            db.execute("INSERT OR REPLACE INTO metadata(key, value) VALUES ('source_files', ?)", (json.dumps(dataset.source_files),))
            db.execute("INSERT OR REPLACE INTO metadata(key, value) VALUES ('warnings', ?)", (json.dumps(dataset.warnings),))
            db.execute("INSERT OR REPLACE INTO metadata(key, value) VALUES ('imported_at', ?)", (datetime.now().astimezone().isoformat(),))
            db.commit()
            return True

    def metadata(self) -> dict[str, str]:
        with self._connect() as db:
            return {row["key"]: row["value"] for row in db.execute("SELECT key, value FROM metadata")}

    def delivery_status(self, incident_key: str, channel: str) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT status FROM deliveries WHERE incident_key=? AND channel=?", (incident_key, channel)).fetchone()
        return row["status"] if row else None

    def record_delivery(self, incident_key: str, channel: str, status: str) -> None:
        with self._connect() as db:
            db.execute("INSERT OR REPLACE INTO deliveries VALUES (?, ?, ?, ?)",
                       (incident_key, channel, status, datetime.now().astimezone().isoformat()))

    def dates(self) -> list[str]:
        with self._connect() as db:
            return [row[0] for row in db.execute("SELECT DISTINCT event_date FROM frames ORDER BY event_date")]

    def frames(self, day: str | None = None, query: str = "", object_type: str = "All", limit: int = 500,
               start_time: str | None = None, end_time: str | None = None) -> list[dict[str, Any]]:
        clauses, params = [], []
        if day:
            clauses.append("event_date=?")
            params.append(day)
        if start_time:
            clauses.append("substr(timestamp, 12, 8)>=?")
            params.append(start_time)
        if end_time:
            clauses.append("substr(timestamp, 12, 8)<=?")
            params.append(end_time)
        if object_type != "All":
            clauses.append("EXISTS (SELECT 1 FROM frame_objects fo WHERE fo.frame_id=frames.frame_id AND fo.object_type=?)")
            params.append(object_type.lower())
        if query.strip():
            clauses.append("(description LIKE ? OR zone LIKE ? OR drone_id LIKE ? OR frame_id LIKE ?)")
            value = f"%{query.strip()}%"
            params.extend([value] * 4)
        sql = "SELECT * FROM frames" + (" WHERE " + " AND ".join(clauses) if clauses else "") + " ORDER BY timestamp LIMIT ?"
        params.append(max(1, min(limit, 50000)))
        with self._connect() as db:
            rows = [dict(row) for row in db.execute(sql, params)]
        for row in rows:
            row["objects"] = json.loads(row.pop("objects_json"))
            row["telemetry"] = json.loads(row.pop("telemetry_json")) if row.get("telemetry_json") else None
        return rows

    def alerts(self, day: str | None = None, level: str = "All") -> list[dict[str, Any]]:
        clauses, params = [], []
        if day:
            clauses.append("event_date=?")
            params.append(day)
        if level != "All":
            clauses.append("level=?")
            params.append(level.upper())
        sql = "SELECT * FROM alerts" + (" WHERE " + " AND ".join(clauses) if clauses else "") + " ORDER BY timestamp DESC"
        with self._connect() as db:
            rows = [dict(row) for row in db.execute(sql, params)]
        for row in rows:
            row["needs_review"] = bool(row["needs_review"])
            row["frame_ids"] = json.loads(row.pop("frame_ids_json"))
        return rows

    def stats(self, day: str | None = None) -> dict[str, int]:
        scope, params = (" WHERE event_date=?", (day,)) if day else ("", ())
        with self._connect() as db:
            frames = db.execute("SELECT COUNT(*) FROM frames" + scope, params).fetchone()[0]
            alert_scope, alert_params = (" WHERE event_date=?", (day,)) if day else ("", ())
            alerts = db.execute("SELECT COUNT(*) FROM alerts" + alert_scope, alert_params).fetchone()[0]
            high = db.execute("SELECT COUNT(*) FROM alerts" + (" WHERE level='HIGH' AND event_date=?" if day else " WHERE level='HIGH'"), (day,) if day else ()).fetchone()[0]
            review = db.execute("SELECT COUNT(*) FROM alerts" + (" WHERE needs_review=1 AND event_date=?" if day else " WHERE needs_review=1"), (day,) if day else ()).fetchone()[0]
            drones = db.execute("SELECT COUNT(*) FROM drones").fetchone()[0]
            matched = db.execute("SELECT COUNT(*) FROM frames WHERE telemetry_json IS NOT NULL" + (" AND event_date=?" if day else ""), (day,) if day else ()).fetchone()[0]
        return {"frames": frames, "alerts": alerts, "high_alerts": high, "needs_review": review, "drones": drones, "telemetry_matched": matched}

    def object_counts(self, day: str | None = None, zone: str | None = None) -> dict[str, int]:
        query = "SELECT fo.object_type, COUNT(*) AS observations FROM frame_objects fo JOIN frames f ON f.frame_id=fo.frame_id"
        params: tuple = ()
        if day:
            query += " WHERE f.event_date=?"
            params = (day,)
        if zone:
            query += " AND" if day else " WHERE"
            query += " f.zone=?"
            params += (zone,)
        query += " GROUP BY fo.object_type ORDER BY observations DESC"
        with self._connect() as db:
            return {row["object_type"]: row["observations"] for row in db.execute(query, params)}

    def object_frame_count(self, object_type: str, day: str | None = None, zone: str | None = None) -> int:
        query = "SELECT COUNT(*) FROM frame_objects fo JOIN frames f ON f.frame_id=fo.frame_id WHERE fo.object_type=?"
        params: tuple = (object_type.lower(),)
        if day:
            query += " AND f.event_date=?"
            params += (day,)
        if zone:
            query += " AND f.zone=?"
            params += (zone,)
        with self._connect() as db:
            return int(db.execute(query, params).fetchone()[0])

    def telemetry_health(self, day: str | None = None) -> dict[str, Any]:
        where = " WHERE substr(timestamp,1,10)=?" if day else ""
        params = (day,) if day else ()
        with self._connect() as db:
            grouped = [dict(row) for row in db.execute(
                "SELECT t.drone_id, COALESCE(d.role, 'unknown') AS role, COUNT(*) AS samples, MIN(t.battery_pct) AS min_battery, MIN(t.timestamp) AS first_seen, MAX(t.timestamp) AS last_seen FROM telemetry t LEFT JOIN drones d ON d.drone_id=t.drone_id" + where.replace("timestamp", "t.timestamp") + " GROUP BY t.drone_id, d.role ORDER BY t.drone_id", params)]
            unmatched = db.execute("SELECT COUNT(*) FROM telemetry t LEFT JOIN frames f ON f.frame_id=t.frame_id WHERE f.frame_id IS NULL" + (" AND substr(t.timestamp,1,10)=?" if day else ""), params).fetchone()[0]
        return {"drones": grouped, "unmatched_telemetry": unmatched}

    def context_search(self, question: str, day: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        stopwords = {"what", "when", "where", "were", "was", "with", "from", "that", "this", "they", "them", "show", "tell", "about", "video", "footage", "frame", "frames", "event", "events", "happened", "observed", "seen", "appeared", "appear", "any", "the", "and", "for", "are", "who", "did", "has", "have", "been", "near", "during", "which", "all"}
        terms = [term.strip(".,?!:;()[]{}\"'").lower() for term in question.split()]
        terms = [term for term in terms if len(term) > 2 and term not in stopwords][:10]
        if not terms:
            return self.frames(day=day, limit=limit)
        clauses = ["description LIKE ?" for _ in terms]
        values = [f"%{term}%" for term in terms]
        sql = "SELECT * FROM frames WHERE (" + " OR ".join(clauses) + ")"
        if day:
            sql += " AND event_date=?"
            values.append(day)
        sql += " ORDER BY timestamp LIMIT ?"
        values.append(limit)
        with self._connect() as db:
            rows = [dict(row) for row in db.execute(sql, values)]
        for row in rows:
            row["objects"] = json.loads(row.pop("objects_json"))
            row["telemetry"] = json.loads(row.pop("telemetry_json")) if row.get("telemetry_json") else None
        return rows

