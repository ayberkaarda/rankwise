"""The API and the worker do their work with the rights of their own roles, and can do no more."""

import secrets
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Connection, create_engine, func, make_url, select, text
from sqlalchemy.exc import DBAPIError

from rankwise.api.app import create_app
from rankwise.config import Settings
from rankwise.db.access import API_RIGHTS, WORKER_RIGHTS, Rights, grant_access
from rankwise.db.models import Base, SourceDocument
from rankwise.db.session import create_engine as create_async_engine
from rankwise.db.session import create_session_factory
from rankwise.evaluation.golden import GoldenQuery, GoldenSet
from rankwise.evaluation.queue import ExperimentQueue
from rankwise.evaluation.runner import ExperimentRunner
from rankwise.evaluation.sets import import_golden
from rankwise.ingest.pipeline import Pipeline
from rankwise.ingest.queue import JobQueue
from rankwise.ingest.worker import Step, experiment_step, ingestion_step
from tests.support.api import AUTHORIZED
from tests.support.hash_embedder import HashEmbedder

PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")


@dataclass(frozen=True)
class Roles:
    owner_url: str
    api_name: str
    api_url: str
    worker_name: str
    worker_url: str


@pytest.fixture
def roles(database_url: str) -> Iterator[Roles]:
    """Two roles of this test's own, because roles belong to the server and not to a database."""
    suffix, password = uuid.uuid4().hex[:12], secrets.token_hex(16)
    names = [f"test_api_{suffix}", f"test_worker_{suffix}"]
    engine = create_engine(database_url)
    with engine.begin() as connection:
        for name in names:
            connection.execute(text(f"CREATE ROLE {name} LOGIN PASSWORD '{password}'"))
        grant_access(connection, *names)
    urls = [
        make_url(database_url)
        .set(username=name, password=password)
        .render_as_string(hide_password=False)
        for name in names
    ]
    yield Roles(database_url, names[0], urls[0], names[1], urls[1])
    with engine.begin() as connection:
        for name in names:
            connection.execute(text(f"DROP OWNED BY {name} CASCADE"))
            connection.execute(text(f"DROP ROLE {name}"))
    engine.dispose()


@pytest.fixture
async def client(roles: Roles) -> AsyncIterator[AsyncClient]:
    app = create_app(Settings(database_url=roles.api_url), embedder=HashEmbedder())
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app), base_url="http://127.0.0.1", headers=AUTHORIZED
        ) as client,
    ):
        yield client


@pytest.fixture
async def worker(roles: Roles) -> AsyncIterator[list[Step]]:
    settings = Settings(database_url=roles.worker_url)
    engine = create_async_engine(roles.worker_url)
    sessions = create_session_factory(engine)
    sources = JobQueue(sessions, lease_seconds=60, max_attempts=3)
    experiments = ExperimentQueue(sessions, lease_seconds=60, max_attempts=3)
    yield [
        ingestion_step(sources, Pipeline(settings, sources, HashEmbedder())),
        experiment_step(
            experiments, ExperimentRunner(settings, engine, experiments, HashEmbedder())
        ),
    ]
    await engine.dispose()


async def _upload(client: AsyncClient, name: str, content: bytes) -> str:
    response = await client.post("/api/sources", files={"file": (name, content)})
    assert response.status_code == 202
    source_id: str = response.json()["id"]
    return source_id


async def test_everything_works_with_the_two_roles(
    roles: Roles, client: AsyncClient, worker: list[Step]
) -> None:
    ingest, measure = worker
    assert (await client.get("/api/health")).json()["database"] == "ok"
    submitted = await client.post(
        "/api/sources", json={"kind": "repo", "uri": "https://github.com/a/b"}
    )
    assert submitted.status_code == 202

    # The second upload replaces the first, and the last one cannot be read.
    for content in (b"# Old\n\ntext\n", b"# Retry\n\nwait with backoff\n"):
        source_id = await _upload(client, "notes.md", content)
    broken_id = await _upload(client, "broken.pdf", b"%PDF-1.7 nonsense")
    while await ingest():
        pass

    assert (await client.get(f"/api/sources/{source_id}")).json()["status"] == "ready"
    assert (await client.get(f"/api/sources/{broken_id}")).json()["status"] == "failed"
    for mode in ("keyword", "vector", "hybrid"):
        found = await client.get("/api/search", params={"q": "backoff", "mode": mode})
        assert found.json()["results"][0]["chunk_key"] == "notes.md#retry#1"
    owner = create_async_engine(roles.owner_url)
    async with create_session_factory(owner).begin() as session:
        assert await session.scalar(select(func.count()).select_from(SourceDocument)) == 1
        golden = GoldenSet(
            "small", "", (GoldenQuery("kw", "backoff", "keyword", ("notes.md#retry#1",)),)
        )
        eval_set = await import_golden(session, golden, uuid.UUID(source_id))
    await owner.dispose()

    created = await client.post(
        "/api/experiments",
        json={
            "name": "modes",
            "eval_set_id": str(eval_set.id),
            "variants": [
                {"label": "Keyword", "mode": "keyword"},
                {"label": "Vector", "mode": "vector"},
            ],
        },
    )
    assert created.status_code == 202
    assert await measure()

    result = (await client.get(f"/api/experiments/{created.json()['id']}")).json()
    assert (result["status"], result["error"]) == ("done", None)
    assert [item["metrics"]["ndcg@10"] for item in result["variants"]] == [1.0, 1.0]
    assert len((await client.get("/api/experiments")).json()["items"]) == 1
    assert len((await client.get("/api/eval-sets")).json()["items"]) == 1


def test_every_table_is_considered() -> None:
    assert set(API_RIGHTS) == {"alembic_version", *Base.metadata.tables}
    assert set(WORKER_RIGHTS) <= set(Base.metadata.tables)


def _held(connection: Connection, role: str) -> dict[str, set[str]]:
    rows = connection.execute(
        text(
            "SELECT c.relname, p.name FROM pg_class c, unnest(CAST(:privileges AS text[])) p(name) "
            "WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r' "
            "AND has_table_privilege(:role, c.oid, p.name)"
        ),
        {"role": role, "privileges": list(PRIVILEGES)},
    )
    held: dict[str, set[str]] = {}
    for table, privilege in rows:
        held.setdefault(table, set()).add(privilege)
    return held


def test_the_roles_have_the_listed_rights_and_no_others(roles: Roles) -> None:
    def listed(rights: Rights) -> dict[str, set[str]]:
        return {table: set(privileges.split(", ")) for table, privileges in rights.items()}

    engine = create_engine(roles.owner_url)
    with engine.begin() as connection:
        # Left over from a version that needed more.
        connection.execute(text(f"GRANT DELETE, TRUNCATE ON source TO {roles.api_name}"))
        grant_access(connection, roles.api_name, roles.worker_name)

        assert _held(connection, roles.api_name) == listed(API_RIGHTS)
        assert _held(connection, roles.worker_name) == listed(WORKER_RIGHTS)
    engine.dispose()


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE TABLE intruder ()",
        "DROP TABLE chunk CASCADE",
        "ALTER TABLE chunk DISABLE TRIGGER ALL",
        "CREATE FUNCTION f() RETURNS int LANGUAGE sql AS 'SELECT 1'",
        "CREATE ROLE intruder",
        "UPDATE eval_query SET query = ''",
        "TRUNCATE chunk CASCADE",
        "COPY (SELECT 1) TO PROGRAM 'cat'",
        "SELECT rolpassword FROM pg_authid",
    ],
)
@pytest.mark.parametrize("service", ["api", "worker"])
def test_forbidden_statements(roles: Roles, service: str, statement: str) -> None:
    engine = create_engine(roles.api_url if service == "api" else roles.worker_url)
    with (
        engine.connect() as connection,
        pytest.raises(DBAPIError, match=r"permission denied|must be owner"),
    ):
        connection.execute(text(statement))
    engine.dispose()


def test_only_the_worker_may_refresh_the_statistics(roles: Roles) -> None:
    for url, allowed in ((roles.worker_url, True), (roles.api_url, False)):
        engine = create_engine(url)
        with engine.connect() as connection:
            if allowed:
                connection.execute(text("SELECT analyze_chunk()"))
            else:
                with pytest.raises(DBAPIError, match="permission denied"):
                    connection.execute(text("SELECT analyze_chunk()"))
        engine.dispose()


def test_the_password_comes_from_a_file(tmp_path: Path) -> None:
    file = tmp_path / "password"
    file.write_text("s3cret/@:\n")

    settings = Settings(
        database_url="postgresql+psycopg://role@db:5432/rankwise", database_password_file=file
    )

    url = make_url(settings.database_url)
    assert (url.username, url.password, url.host) == ("role", "s3cret/@:", "db")
