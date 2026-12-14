"""Command line entry point: `rankwise worker` and `rankwise seed-demo`."""

import argparse
import asyncio
import sys
from collections.abc import Coroutine, Sequence
from typing import Any

from rankwise.config import Settings
from rankwise.db.session import create_engine, create_session_factory
from rankwise.telemetry import configure_logging


async def _seed_demo(settings: Settings) -> None:
    from rankwise.ingest.demo import DEMO_NAME, DEMO_URI
    from rankwise.ingest.queue import submit_repository

    engine = create_engine(settings.database_url)
    try:
        async with create_session_factory(engine).begin() as session:
            submission = await submit_repository(
                session, uri=DEMO_URI, identity=DEMO_URI, name=DEMO_NAME
            )
    finally:
        await engine.dispose()
    print(f"{DEMO_NAME}: {submission.status.value} as source {submission.id}")


async def _worker(settings: Settings) -> None:
    # Loads the model runtime, which the other commands do not need.
    from rankwise.ingest.worker import run_worker

    await run_worker(settings)


_COMMANDS = {"worker": _worker, "seed-demo": _seed_demo}


def _run(main: Coroutine[Any, Any, None]) -> None:
    # psycopg cannot run on the proactor loop, which is the default on Windows.
    factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=factory) as runner:
        runner.run(main)


def main(arguments: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="rankwise")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("worker", help="ingest queued sources until stopped")
    commands.add_parser("seed-demo", help="queue the bundled demo corpus")
    command: str = parser.parse_args(arguments).command

    settings = Settings()
    configure_logging(f"rankwise-{command}", settings.log_level)
    _run(_COMMANDS[command](settings))


if __name__ == "__main__":
    main()
