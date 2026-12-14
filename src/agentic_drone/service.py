from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .agent import GroundedAnalyst
from .config import Settings
from .ingestion import Dataset, DatasetLoader
from .models import Alert
from .notifications import NotificationService
from .repository import SQLiteRepository
from .rules import RULES_VERSION, build_alerts


@dataclass
class DroneAnalystService:
    settings: Settings
    repository: SQLiteRepository
    analyst: GroundedAnalyst
    notifications: NotificationService
    dataset: Dataset
    alerts: tuple[Alert, ...]
    changed: bool

    @classmethod
    def create(cls, settings: Settings | None = None) -> "DroneAnalystService":
        settings = settings or Settings.from_env()
        repository = SQLiteRepository(settings.database_path)
        dataset = DatasetLoader().load(settings.data_dir)
        alerts = build_alerts(dataset.frames, dataset.telemetry, dataset.drones, dataset.context)
        changed = repository.sync(dataset, alerts, pipeline_version=RULES_VERSION)
        service = cls(settings, repository, GroundedAnalyst(repository, settings, dataset.context), NotificationService(settings), dataset, alerts, changed)
        if changed:
            service._dispatch_recent_alerts()
        return service

    def refresh(self) -> bool:
        """Re-import changed source files and preserve per-alert notification status."""
        latest = DatasetLoader().load(self.settings.data_dir)
        if latest.source_hash == self.dataset.source_hash:
            self.changed = False
            return False
        self.dataset = latest
        self.alerts = build_alerts(latest.frames, latest.telemetry, latest.drones, latest.context)
        self.analyst.context = latest.context
        self.analyst._summary_cache.clear()
        self.changed = self.repository.sync(latest, self.alerts, pipeline_version=RULES_VERSION)
        if self.changed:
            self._dispatch_recent_alerts()
        return self.changed

    def _dispatch_recent_alerts(self) -> None:
        """Deliver only newly indexed incidents from the last 15 minutes; sample history is never SMSed."""
        cutoff = datetime.now().astimezone() - timedelta(minutes=15)
        for alert in self.alerts:
            if alert.timestamp < cutoff:
                continue
            if self.settings.sns_topic_arn and self.repository.delivery_status(alert.incident_key, "sns") is None:
                status = self.notifications.send_alert(alert)
                self.repository.record_delivery(alert.incident_key, "sns", status)
            if alert.rule_id == "DRONE_FAULT" and self.settings.notification_email and self.settings.smtp_host:
                if self.repository.delivery_status(alert.incident_key, "email") is None:
                    status = self.notifications.send_maintenance_email(
                        f"Drone maintenance: {alert.title}",
                        f"{alert.reason}\n\nRecommended action: {alert.recommendation}\nAlert time: {alert.timestamp.isoformat()}",
                    )
                    self.repository.record_delivery(alert.incident_key, "email", status)

