from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration, read from `RANKWISE_*` environment variables."""

    model_config = SettingsConfigDict(env_prefix="RANKWISE_", extra="ignore")

    # The default matches the database published by deploy/docker-compose.yml.
    database_url: str = "postgresql+psycopg://rankwise:rankwise@127.0.0.1:55480/rankwise"
    embedding_model_dir: Path = Path(".models/bge-small-en-v1.5")
    health_timeout_seconds: float = Field(default=3.0, gt=0)
    log_level: str = "INFO"
