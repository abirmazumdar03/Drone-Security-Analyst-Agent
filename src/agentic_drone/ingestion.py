from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .detection import extract_objects
from .models import Drone, Frame, Telemetry


def _timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))


def _number(row: dict[str, str], name: str) -> float | None:
    value = row.get(name, "").strip()
    return float(value) if value else None


def _read_dicts(path: Path, delimiter: str) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter=delimiter)
        return [{(key or "").strip(): (value or "").strip() for key, value in row.items()} for row in reader]


@dataclass(frozen=True)
class Dataset:
    frames: tuple[Frame, ...]
    telemetry: tuple[Telemetry, ...]
    drones: tuple[Drone, ...]
    warnings: tuple[str, ...]
    source_hash: str
    source_files: tuple[str, ...]
    context: dict[str, tuple[dict[str, str], ...]]


class DatasetLoader:
    """Load and normalize the supplied CSV/pipe-delimited footage files."""

    REQUIRED_FILES = ("frames.txt", "telemetry.csv", "drones.csv")

    def load(self, data_dir: Path) -> Dataset:
        missing = [name for name in self.REQUIRED_FILES if not (data_dir / name).is_file()]
        if missing:
            raise FileNotFoundError(f"Required input file(s) missing under {data_dir}: {', '.join(missing)}")

        telemetry_rows: list[Telemetry] = []
        warnings: list[str] = []
        for index, row in enumerate(_read_dicts(data_dir / "telemetry.csv", ","), start=2):
            try:
                telemetry_rows.append(Telemetry(
                    timestamp=_timestamp(row["timestamp"]), drone_id=row["drone_id"],
                    drone_role=row.get("drone_role", ""), patrol_id=row.get("patrol_id", ""),
                    flight_type=row.get("flight_type", ""), frame_id=row.get("frame_id", ""),
                    zone=row.get("zone", ""), latitude=_number(row, "latitude"), longitude=_number(row, "longitude"),
                    altitude_m=_number(row, "altitude_m"), speed_mps=_number(row, "speed_mps"),
                    heading_deg=_number(row, "heading_deg"), battery_pct=_number(row, "battery_pct"),
                    flight_status=row.get("flight_status", "unknown"), camera_mode=row.get("camera_mode", ""),
                    motor_vibration_mm_s=_number(row, "motor_vibration_mm_s"), wind_speed_mps=_number(row, "wind_speed_mps"),
                ))
            except (KeyError, ValueError) as error:
                warnings.append(f"telemetry.csv row {index} skipped: {error}")

        by_frame: dict[str, Telemetry] = {}
        for record in telemetry_rows:
            if record.frame_id:
                by_frame.setdefault(record.frame_id, record)

        frame_rows = _read_dicts(data_dir / "frames.txt", "|")
        frames_by_id: dict[str, Frame] = {}
        duplicate_count = 0
        for index, row in enumerate(frame_rows, start=2):
            try:
                description = row["description"]
                frame = Frame(
                    timestamp=_timestamp(row["timestamp"]), drone_id=row["drone_id"],
                    frame_id=row["frame_id"], zone=row["zone"],
                    confidence=max(0.0, min(1.0, float(row["confidence"]))), description=description,
                    telemetry=by_frame.get(row["frame_id"]), objects=extract_objects(description),
                )
                prior = frames_by_id.get(frame.frame_id)
                if prior:
                    duplicate_count += 1
                    if frame.confidence > prior.confidence:
                        frames_by_id[frame.frame_id] = frame
                else:
                    frames_by_id[frame.frame_id] = frame
            except (KeyError, ValueError) as error:
                warnings.append(f"frames.txt row {index} skipped: {error}")
        if duplicate_count:
            warnings.append(f"Ignored {duplicate_count} duplicate frame row(s), keeping the highest-confidence record.")

        drones: list[Drone] = []
        for index, row in enumerate(_read_dicts(data_dir / "drones.csv", ","), start=2):
            try:
                drones.append(Drone(
                    drone_id=row["drone_id"], role=row.get("drone_role", ""), drone_type=row.get("drone_type", ""),
                    dock_id=row.get("dock_id", ""), max_flight_min=int(row["max_flight_min"]),
                    recharge_min=int(row["recharge_min"]), return_battery_pct=float(row["return_battery_pct"]),
                    patrol_altitude_m=float(row["patrol_altitude_m"]), max_wind_mps=float(row["max_wind_mps"]),
                ))
            except (KeyError, ValueError) as error:
                warnings.append(f"drones.csv row {index} skipped: {error}")

        linked = sum(frame.telemetry is not None for frame in frames_by_id.values())
        if linked != len(frames_by_id) or linked != len(telemetry_rows):
            missing_frame_telemetry = len(frames_by_id) - linked
            unmatched_telemetry = len(telemetry_rows) - linked
            warnings.append(f"Frame/telemetry coverage: {linked:,}/{len(frames_by_id):,} frames have matching telemetry; {missing_frame_telemetry:,} frame(s) lack telemetry and {unmatched_telemetry:,} telemetry row(s) do not join by frame ID.")
        optional_files = ("patrol_log.txt", "weather.txt", "known_list.txt", "access_log.txt", "visit_schedule.txt", "maintenance_log.txt", "operator_actions.txt")
        absent = [name for name in optional_files if not (data_dir / name).is_file()]
        if absent:
            warnings.append("Optional context files not supplied: " + ", ".join(absent) + ". Patrol cancellation, badge authorization, known-vehicle, schedule, and maintenance decisions may require operator review.")
        optional_paths = tuple(data_dir / name for name in optional_files if (data_dir / name).is_file())
        input_paths = tuple(data_dir / name for name in self.REQUIRED_FILES) + optional_paths
        digest = hashlib.sha256()
        for path in input_paths:
            digest.update(path.name.encode())
            digest.update(path.read_bytes())
        context: dict[str, tuple[dict[str, str], ...]] = {}
        for path in optional_paths:
            lines = [line for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
            if not lines:
                context[path.name] = ()
            elif "|" in lines[0]:
                context[path.name] = tuple(_read_dicts(path, "|"))
            else:
                context[path.name] = tuple({"text": line.strip()} for line in lines)
        return Dataset(
            frames=tuple(sorted(frames_by_id.values(), key=lambda item: item.timestamp)),
            telemetry=tuple(telemetry_rows), drones=tuple(drones), warnings=tuple(warnings),
            source_hash=digest.hexdigest(), source_files=tuple(path.name for path in input_paths), context=context,
        )

