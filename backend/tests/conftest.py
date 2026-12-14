import asyncio
from collections.abc import Callable, Mapping


def pytest_asyncio_loop_factories() -> Mapping[str, Callable[[], asyncio.AbstractEventLoop]]:
    # psycopg cannot run on the proactor loop, which is the default on Windows.
    return {"selector": asyncio.SelectorEventLoop}
