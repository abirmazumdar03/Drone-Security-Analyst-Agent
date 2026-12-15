from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
import logging
from pathlib import Path

from .agent import GroundedAnalyst
from .config import Settings
from .ingestion import Dataset, DatasetLoader
from .models import Alert
from .notifications import NotificationService
from .repository import SQLiteRepository
from .rules import RULES_VERSION, build_alerts
from .vector_index import VectorIndex, build_records

logger = logging.getLogger(__name__)


def _safe_error(error: Exception, settings: Settings) -> str:
    message = str(error)
    for secret in (settings.primary_llm_api_key, settings.fallback_llm_api_key, settings.pinecone_api_key):
        if secret:
            message = message.replace(secret, "[REDACTED]")
    return message[:500]


@lru_cache(maxsize=2)
def _embeddings_for(model_name: str):
    from langchain_huggingface import HuggingFaceEmbeddings
    return HuggingFaceEmbeddings(model_name=model_name, encode_kwargs={"normalize_embeddings": True})


@dataclass
class DroneAnalystService:
    settings: Settings
    repository: SQLiteRepository
    analyst: GroundedAnalyst
    notifications: NotificationService
    dataset: Dataset
    alerts: tuple[Alert, ...]
    changed: bool
    vector_index: VectorIndex | None = None
    vector_error: str | None = None
    agent: object | None = None
    agent_error: str | None = None

    @classmethod
    def create(cls, settings: Settings | None = None) -> "DroneAnalystService":
        settings = settings or Settings.from_env()
        repository = SQLiteRepository(settings.database_path)
        dataset = DatasetLoader().load(settings.data_dir)
        alerts = build_alerts(dataset.frames, dataset.telemetry, dataset.drones, dataset.context)
        changed = repository.sync(dataset, alerts, pipeline_version=RULES_VERSION)
        service = cls(settings, repository, GroundedAnalyst(repository, settings, dataset.context), NotificationService(settings), dataset, alerts, changed)
        service._sync_vector_index()
        if settings.primary_llm_api_key:
            try:
                from .tools import build_tools
                from .agent_runner import build_agent
                service.agent = build_agent(settings, build_tools(repository, lambda: service.dataset, service.vector_index), repository.dates())
            except Exception as error:
                logger.exception("Could not initialize LangChain agent")
                service.agent_error = _safe_error(error, settings)
        if changed:
            service._dispatch_recent_alerts()
        return service

    def _sync_vector_index(self) -> None:
        self.vector_index = None
        self.vector_error = None
        if not (self.settings.pinecone_api_key and self.settings.index_name):
            self.vector_error = "PINECONE_API_KEY or INDEX_NAME is not configured"
            return
        try:
            embeddings = _embeddings_for(self.settings.embedding_model)
            self.vector_index = VectorIndex(self.settings.pinecone_api_key, self.settings.index_name,
                                            embeddings, self.settings.embedding_model)
            self.vector_index.sync(build_records(self.dataset.frames))
        except Exception as error:
            logger.exception("Pinecone vector index initialization/sync failed")
            self.vector_index = None
            self.vector_error = _safe_error(error, self.settings)

    def refresh(self) -> bool:
        """Re-import changed source files and preserve per-alert notification status."""
        latest = DatasetLoader().load(self.settings.data_dir)
        if latest.source_hash == self.dataset.source_hash:
            self.changed = False
            self._sync_vector_index()
            return False
        self.dataset = latest
        self.alerts = build_alerts(latest.frames, latest.telemetry, latest.drones, latest.context)
        self.analyst.context = latest.context
        self.analyst._summary_cache.clear()
        self._sync_vector_index()
        self.agent = None
        self.agent_error = None
        if self.settings.primary_llm_api_key:
            try:
                from .tools import build_tools
                from .agent_runner import build_agent
                self.agent = build_agent(self.settings, build_tools(self.repository, lambda: self.dataset, self.vector_index), self.repository.dates())
            except Exception as error:
                logger.exception("Could not rebuild LangChain agent after refresh")
                self.agent_error = _safe_error(error, self.settings)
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

