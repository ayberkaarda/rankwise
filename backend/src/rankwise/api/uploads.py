"""How many uploads may be on their way at the same time."""

from collections.abc import Iterator
from contextlib import contextmanager


class NoUploadSlotError(Exception):
    """Too many uploads are being received."""


class UploadSlots:
    """Counts the uploads that are being received, checked and stored.

    Each holds its file in memory or in /tmp, which no other limit covers: the size limit is for one
    file, and the queue and the storage are checked once the file is complete. Nobody waits for a
    place, because a waiting connection costs something too. Belongs to one event loop.
    """

    def __init__(self, size: int) -> None:
        self._free = size

    @contextmanager
    def take(self) -> Iterator[None]:
        """Hold a place, or raise `NoUploadSlotError`. However the block ends, the place is free."""
        if self._free == 0:
            raise NoUploadSlotError
        self._free -= 1
        try:
            yield
        finally:
            self._free += 1
