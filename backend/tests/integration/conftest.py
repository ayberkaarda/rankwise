"""Integration tests run against a real PostgreSQL with pgvector.

RANKWISE_TEST_DATABASE_URL names a server on which the user may create databases. Every test gets
databases of its own, so tests never see each other's rows. A missing URL is a failure, not a skip.
"""

import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, make_url, text

BACKEND_DIR = Path(__file__).parents[2]


@contextmanager
def temporary_database(server_url: str, template: str = "template1") -> Iterator[str]:
    name = f"rankwise_test_{uuid.uuid4().hex}"
    server = create_engine(server_url, isolation_level="AUTOCOMMIT")
    try:
        with server.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}" TEMPLATE "{template}"'))
        try:
            yield make_url(server_url).set(database=name).render_as_string(hide_password=False)
        finally:
            with server.connect() as connection:
                connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
    finally:
        server.dispose()


def make_alembic_config(database_url: str) -> Config:
    config = Config(BACKEND_DIR / "alembic.ini")
    config.attributes["database_url"] = database_url
    return config


@pytest.fixture(scope="session")
def server_url() -> str:
    url = os.environ.get("RANKWISE_TEST_DATABASE_URL")
    if not url:
        pytest.fail(
            "RANKWISE_TEST_DATABASE_URL is not set. Start PostgreSQL with "
            "`docker compose -f deploy/docker-compose.yml up -d db` and see README.md, "
            "or run only `pytest tests/unit`."
        )
    return url


@pytest.fixture
def empty_database_url(server_url: str) -> Iterator[str]:
    with temporary_database(server_url) as url:
        yield url


@pytest.fixture(scope="session")
def migrated_template(server_url: str) -> Iterator[str]:
    with temporary_database(server_url) as url:
        command.upgrade(make_alembic_config(url), "head")
        database = make_url(url).database
        assert database is not None
        yield database


@pytest.fixture
def database_url(server_url: str, migrated_template: str) -> Iterator[str]:
    """A fresh database at the latest migration."""
    with temporary_database(server_url, template=migrated_template) as url:
        yield url
