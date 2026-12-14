from pathlib import Path
from typing import Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The largest number of results that one search request may ask for.
MAX_RESULTS = 50


class Settings(BaseSettings):
    """Runtime configuration, read from `RANKWISE_*` environment variables."""

    model_config = SettingsConfigDict(env_prefix="RANKWISE_", extra="ignore")

    # The default matches the database published by deploy/docker-compose.yml.
    database_url: str = "postgresql+psycopg://rankwise:rankwise@127.0.0.1:55480/rankwise"
    embedding_model_dir: Path = Path(".models/bge-small-en-v1.5")
    health_timeout_seconds: float = Field(default=3.0, gt=0)
    log_level: str = "INFO"

    # Search: candidates per side, the constant of RRF, and the breadth of the HNSW scan.
    search_candidates: int = Field(default=50, ge=MAX_RESULTS)
    search_rrf_k: int = Field(default=60, ge=1)
    search_ef_search: int = Field(default=100, le=1000)
    search_timeout_seconds: float = Field(default=10, gt=0)

    @model_validator(mode="after")
    def _check_ef_search(self) -> Self:
        if self.search_ef_search < self.search_candidates:
            raise ValueError("search_ef_search must not be smaller than search_candidates")
        return self
