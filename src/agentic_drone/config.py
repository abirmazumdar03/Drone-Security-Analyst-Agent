from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    database_path: Path
    primary_llm_api_key: str | None
    fallback_llm_api_key: str | None
    primary_llm_base_url: str
    fallback_llm_base_url: str | None
    llm_model: str
    fallback_llm_model: str
    aws_region: str
    sns_topic_arn: str | None
    notification_email: str | None
    smtp_host: str | None
    smtp_port: int
    smtp_from_email: str | None
    smtp_starttls: bool
    notification_dry_run: bool
    pinecone_api_key: str | None = None
    index_name: str | None = None
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"

    @classmethod
    def from_env(cls) -> "Settings":
        # A small .env reader keeps local setup dependency-light; process env wins.
        env_file = ROOT / ".env"
        if env_file.is_file():
            for line in env_file.read_text(encoding="utf-8").splitlines():
                key, separator, value = line.partition("=")
                key, value = key.strip(), value.strip().strip("\"'")
                if separator and key and not key.startswith("#"):
                    os.environ.setdefault(key, value)
        return cls(
            data_dir=Path(os.getenv("DATA_DIR", str(ROOT / "data" / "input"))),
            database_path=Path(os.getenv("DATABASE_PATH", str(ROOT / "data" / "drone_analytics.sqlite3"))),
            primary_llm_api_key=os.getenv("GROQ_API_KEY"),
            fallback_llm_api_key=os.getenv("FALLBACK_LLM_API_KEY"),
            # The Groq SDK's generated resource path already includes /openai/v1.
            primary_llm_base_url=os.getenv("GROQ_BASE_URL", "https://api.groq.com"),
            fallback_llm_base_url=os.getenv("FALLBACK_LLM_BASE_URL"),
            llm_model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
            fallback_llm_model=os.getenv("FALLBACK_LLM_MODEL", "openai/gpt-oss-120b"),
            aws_region=os.getenv("AWS_REGION", "ap-south-1"),
            sns_topic_arn=os.getenv("AWS_SNS_TOPIC_ARN"),
            notification_email=os.getenv("MAINTENANCE_EMAIL"),
            smtp_host=os.getenv("SMTP_HOST"),
            smtp_port=int(os.getenv("SMTP_PORT", "587")),
            smtp_from_email=os.getenv("SMTP_FROM_EMAIL"),
            smtp_starttls=os.getenv("SMTP_STARTTLS", "true").lower() in {"1", "true", "yes"},
            notification_dry_run=os.getenv("NOTIFICATION_DRY_RUN", "true").lower() in {"1", "true", "yes"},
            pinecone_api_key=os.getenv("PINECONE_API_KEY"),
            index_name=os.getenv("INDEX_NAME"),
            embedding_model=os.getenv("EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2"),
        )
