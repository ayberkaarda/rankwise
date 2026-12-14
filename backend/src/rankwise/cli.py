"""Command line entry point: `rankwise worker`, `seed-demo`, `load-golden` and `grant-access`."""

import argparse
import asyncio
import sys
from collections.abc import Coroutine, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rankwise.config import Settings
from rankwise.db.session import create_engine, create_session_factory
from rankwise.telemetry import configure_logging

if TYPE_CHECKING:
    from rankwise.evaluation.golden import GoldenSet


async def _seed_demo(settings: Settings) -> None:
    from rankwise.evaluation.demo import seed_demo

    golden = _read_golden(settings.demo_golden_file)
    engine = create_engine(settings.database_url)
    try:
        async with create_session_factory(engine).begin() as session:
            lines = await seed_demo(session, settings, golden)
    finally:
        await engine.dispose()
    print("\n".join(lines))


async def _load_golden(settings: Settings, file: Path, source: str) -> None:
    from rankwise.db.models import Source
    from rankwise.evaluation.golden import GoldenSetError
    from rankwise.evaluation.sets import SourceNameError, find_source, import_golden

    golden = _read_golden(file)
    engine = create_engine(settings.database_url)
    try:
        async with create_session_factory(engine).begin() as session:
            source_id = await find_source(session, source)
            chosen = await session.get_one(Source, source_id)
            address = chosen.uri
            imported = await import_golden(session, golden, source_id)
    except (GoldenSetError, SourceNameError) as error:
        sys.exit(f"{file}: {error}")
    finally:
        await engine.dispose()
    state = "loaded" if imported.created else "unchanged"
    print(
        f"{golden.name}: {len(golden.queries)} queries, {state} as evaluation set {imported.id} "
        f"for source {source_id} ({address})"
    )


def _read_golden(file: Path) -> "GoldenSet":
    from rankwise.evaluation.golden import MAX_FILE_BYTES, GoldenSetError, load_golden

    try:
        with file.open("rb") as stream:
            # One more than allowed, so that a longer file is still recognised as too large.
            return load_golden(stream.read(MAX_FILE_BYTES + 1).decode("utf-8"))
    except (GoldenSetError, OSError, UnicodeDecodeError) as error:
        sys.exit(f"{file}: {error}")


def _grant_access(settings: Settings) -> None:
    from sqlalchemy import create_engine as create_sync_engine

    from rankwise.db.access import grant_access

    engine = create_sync_engine(settings.database_url)
    try:
        with engine.begin() as connection:
            grant_access(connection)
    finally:
        engine.dispose()
    print("the API and the worker have their rights")


async def _worker(settings: Settings) -> None:
    # Loads the model runtime, which the other commands do not need.
    from rankwise.ingest.worker import run_worker

    await run_worker(settings)


def _run(main: Coroutine[Any, Any, None]) -> None:
    # psycopg cannot run on the proactor loop, which is the default on Windows.
    factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=factory) as runner:
        runner.run(main)


def main(arguments: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="rankwise")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("worker", help="ingest sources and run experiments until stopped")
    commands.add_parser(
        "seed-demo", help="queue the bundled demo corpus with its golden set and experiment"
    )
    commands.add_parser(
        "grant-access", help="give the database roles of the API and the worker their rights"
    )
    load = commands.add_parser("load-golden", help="store a golden set for a source")
    load.add_argument("file", type=Path, help="YAML file, see demo/golden/README.md")
    load.add_argument("--source", required=True, help="source ID, address or unambiguous name")
    options = parser.parse_args(arguments)

    settings = Settings()
    configure_logging(f"rankwise-{options.command}", settings.log_level)
    match options.command:
        case "worker":
            _run(_worker(settings))
        case "seed-demo":
            _run(_seed_demo(settings))
        case "grant-access":
            _grant_access(settings)
        case "load-golden":
            _run(_load_golden(settings, options.file, options.source))


if __name__ == "__main__":
    main()
