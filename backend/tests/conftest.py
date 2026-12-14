import asyncio
import os
from collections.abc import Callable, Mapping

from tests.support.api import TOKEN

# The API does not start without one. Set here, so that no test uses the token of a real stack.
os.environ["RANKWISE_ACCESS_TOKEN"] = TOKEN
os.environ.pop("RANKWISE_ACCESS_TOKEN_FILE", None)


def pytest_asyncio_loop_factories() -> Mapping[str, Callable[[], asyncio.AbstractEventLoop]]:
    # psycopg cannot run on the proactor loop, which is the default on Windows.
    return {"selector": asyncio.SelectorEventLoop}
