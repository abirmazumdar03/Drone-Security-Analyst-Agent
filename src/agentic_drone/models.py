from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class Drone:
    drone_id: str
    role: str
    drone_type: str
    dock_id: str
    max_flight_min: int
    recharge_min: int
    return_battery_pct: float
    patrol_altitude_m: float
    max_wind_mps: float


@dataclass(frozen=True)
class Telemetry:
    timestamp: datetime
    drone_id: str
    drone_role: str
    patrol_id: str
    flight_type: str
    frame_id: str
    zone: str
    latitude: float | None
    longitude: float | None
    altitude_m: float | None
    speed_mps: float | None
    heading_deg: float | None
    battery_pct: float | None
    flight_status: str
    camera_mode: str
    motor_vibration_mm_s: float | None
    wind_speed_mps: float | None

    def as_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["timestamp"] = self.timestamp.isoformat()
        return result


@dataclass(frozen=True)
class Frame:
    timestamp: datetime
    drone_id: str
    frame_id: str
    zone: str
    confidence: float
    description: str
    telemetry: Telemetry | None = None
    objects: tuple[str, ...] = field(default_factory=tuple)

    @property
    def local_time(self) -> str:
        return self.timestamp.strftime("%H:%M:%S")

    @property
    def event_date(self) -> str:
        return self.timestamp.date().isoformat()

    def as_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp.isoformat(),
            "drone_id": self.drone_id,
            "frame_id": self.frame_id,
            "zone": self.zone,
            "confidence": self.confidence,
            "description": self.description,
            "objects": list(self.objects),
            "telemetry": self.telemetry.as_dict() if self.telemetry else None,
        }


@dataclass(frozen=True)
class Alert:
    rule_id: str
    level: str
    title: str
    reason: str
    recommendation: str
    timestamp: datetime
    end_timestamp: datetime
    zone: str
    confidence: float
    frame_ids: tuple[str, ...]
    incident_key: str
    needs_review: bool = False
    dispatch_drone_id: str | None = None
    notification_status: str = "not_configured"

    def as_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["timestamp"] = self.timestamp.isoformat()
        result["end_timestamp"] = self.end_timestamp.isoformat()
        result["frame_ids"] = list(self.frame_ids)
        return result

