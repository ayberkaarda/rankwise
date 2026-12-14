"""A module docstring belongs to no symbol."""

import functools
from typing import overload

LIMIT = 3


# Explains the decorator below.
@functools.cache
def build(size: int) -> "Queue":
    """Build a queue."""

    def helper() -> int:
        return size

    return Queue(helper())


class Queue:
    """Holds items in order."""

    size = 0

    class Full(Exception):
        """Raised when there is no room."""

    def __init__(self, size: int) -> None:
        self._size = size

    @property
    def limit(self) -> int:
        return self._size

    @limit.setter
    def limit(self, value: int) -> None:
        self._size = value

    async def drain(self) -> None: ...


@overload
def parse(value: str) -> str: ...
@overload
def parse(value: int) -> int: ...
def parse(value):
    return value


if LIMIT:

    def conditional() -> None:
        pass
