from pathlib import Path
from typing import Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import make_url

_MIB = 1024 * 1024

# The largest number of results that one search request may ask for.
MAX_RESULTS = 50


class Settings(BaseSettings):
    """Runtime configuration, read from `RANKWISE_*` environment variables."""

    # Messages about wrong values would otherwise repeat them, and some are secrets.
    model_config = SettingsConfigDict(
        env_prefix="RANKWISE_", extra="ignore", hide_input_in_errors=True
    )

    # Without a password, which is different in every installation.
    database_url: str = "postgresql+psycopg://rankwise_owner@127.0.0.1:55480/rankwise"
    # A file with the password, which then is in no environment variable. It is added to the URL.
    database_password_file: Path | None = None
    embedding_model_dir: Path = Path(".models/bge-small-en-v1.5")
    health_timeout_seconds: float = Field(default=3.0, gt=0)
    log_level: str = "INFO"
    allowed_hosts: tuple[str, ...] = ("localhost", "127.0.0.1", "[::1]")

    # What every client of the API has to know. The API refuses to start without it, the worker and
    # the other commands do not need it. The file counts if the variable is missing or empty.
    access_token: SecretStr | None = None
    access_token_file: Path | None = None
    # For a proxy that ends TLS and does not send X-Forwarded-Proto.
    session_cookie_secure: bool = False

    # Prose chunking. Changing either value re-chunks a source the next time it is ingested.
    chunk_max_chars: int = Field(default=1800, ge=200)
    chunk_overlap: int = Field(default=200, ge=0)

    # Limits on what is accepted before the worker has had a look at it.
    max_unfinished_jobs: int = Field(default=100, gt=0)
    max_stored_upload_bytes: int = Field(default=1024 * _MIB, gt=0)
    # Uploads on their way at the same time. deploy/nginx.conf has the same number.
    max_concurrent_uploads: int = Field(default=8, gt=0)
    upload_timeout_seconds: float = Field(default=120, gt=0)

    # The whole index, over all sources. 50,000 chunks of ordinary size took 390 MB on disk, with
    # their vectors and search indexes.
    max_index_chunks: int = Field(default=250_000, gt=0)
    max_index_bytes: int = Field(default=1024 * _MIB, gt=0)

    # Each statement of a request, apart from searches, which have a limit for all of theirs.
    statement_timeout_seconds: float = Field(default=10, gt=0)

    # Limits on untrusted input.
    max_upload_bytes: int = Field(default=20 * _MIB, gt=0)
    max_pdf_pages: int = Field(default=500, gt=0)
    max_repo_bytes: int = Field(default=200 * _MIB, gt=0)
    max_repo_files: int = Field(default=5000, gt=0)
    max_repo_text_bytes: int = Field(default=50 * _MIB, gt=0)
    max_repo_file_bytes: int = Field(default=512 * 1024, gt=0)
    max_source_chunks: int = Field(default=50_000, gt=0)
    # Text, keys and headers of all chunks. The worker holds them in memory.
    max_source_bytes: int = Field(default=100 * _MIB, gt=0)
    fetch_timeout_seconds: float = Field(default=300, gt=0)
    parse_timeout_seconds: float = Field(default=60, gt=0)
    job_timeout_seconds: float = Field(default=3600, gt=0)

    # Worker.
    worker_poll_seconds: float = Field(default=1, gt=0)
    worker_lease_seconds: float = Field(default=60, gt=0)
    worker_max_attempts: int = Field(default=3, ge=1)

    demo_corpus_dir: Path = Path("../demo/corpus")
    demo_golden_file: Path = Path("../demo/golden/resilience.yaml")

    # Experiments that may wait or run at a time.
    max_unfinished_experiments: int = Field(default=20, gt=0)

    @model_validator(mode="after")
    def _add_database_password(self) -> Self:
        if self.database_password_file is not None:
            password = self.database_password_file.read_text(encoding="utf-8").strip()
            url = make_url(self.database_url).set(password=password)
            self.database_url = url.render_as_string(hide_password=False)
        return self

    @model_validator(mode="after")
    def _read_access_token(self) -> Self:
        if self.access_token is not None and not self.access_token.get_secret_value():
            self.access_token = None
        if self.access_token is None and self.access_token_file is not None:
            content = self.access_token_file.read_text(encoding="utf-8")
            self.access_token = SecretStr(content.strip())
        return self

    @model_validator(mode="after")
    def _check_overlap(self) -> Self:
        if self.chunk_overlap >= self.chunk_max_chars:
            raise ValueError("chunk_overlap must be smaller than chunk_max_chars")
        return self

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
