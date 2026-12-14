"""Chunk untrusted files in a child process that can be killed.

A hostile file can keep a regular expression or a PDF reader busy for hours, exhaust memory, or
crash a native parser. Threads cannot be stopped, so every file is handled by one long-lived child,
which is replaced when it misses its deadline or dies.
"""

import contextlib
import logging
import multiprocessing
import sys
from multiprocessing.connection import Connection
from types import TracebackType
from typing import Any, Self

from rankwise.ingest.chunk import ChunkDraft
from rankwise.ingest.errors import UnusableFileError
from rankwise.ingest.formats import ChunkingOptions, chunk_file

logger = logging.getLogger(__name__)

_MEMORY_LIMIT_BYTES = 2 * 1024**3
# Covers the start of the interpreter, which the first file after a (re)start has to wait for.
_START_ALLOWANCE_SECONDS = 30

type _Reply = list[ChunkDraft] | str


def _limit_memory() -> None:
    if sys.platform != "win32":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (_MEMORY_LIMIT_BYTES, _MEMORY_LIMIT_BYTES))


def _serve(connection: Connection, options: ChunkingOptions) -> None:
    _limit_memory()
    # pypdf warns about every oddity of a damaged file.
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    with contextlib.suppress(EOFError, KeyboardInterrupt):
        while True:
            path, data = connection.recv()
            reply: _Reply
            try:
                reply = chunk_file(path, data, options)
            except UnusableFileError as error:
                reply = str(error)
            except (MemoryError, RecursionError):
                reply = "The file is too complex to process"
            connection.send(reply)


class IsolatedChunker:
    """Blocking and not thread-safe: one job uses one instance from one thread at a time."""

    def __init__(self, options: ChunkingOptions, timeout_seconds: float) -> None:
        self._options = options
        self._timeout = timeout_seconds
        # The parent runs threads, with which fork is unsafe.
        self._context = multiprocessing.get_context("spawn")
        self._process: multiprocessing.process.BaseProcess | None = None
        self._connection: Connection | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def chunk(self, path: str, data: bytes) -> list[ChunkDraft]:
        """Chunk one file, or raise `UnusableFileError`."""
        timeout = self._timeout
        if self._connection is None:
            self._connection = self._start()
            timeout += _START_ALLOWANCE_SECONDS
        try:
            self._connection.send((path, data))
            if not self._connection.poll(timeout):
                logger.warning("chunking %r was stopped after %.0f s", path, timeout)
                self.close()
                raise UnusableFileError("The file took too long to process")
            reply: _Reply = self._connection.recv()
        except (EOFError, OSError):
            logger.warning("the chunking process died on %r", path)
            self.close()
            raise UnusableFileError("The file could not be processed") from None
        if isinstance(reply, str):
            raise UnusableFileError(reply)
        return reply

    def _start(self) -> Connection:
        # Windows and POSIX return different classes with the same methods.
        pipe: tuple[Any, Any] = self._context.Pipe()
        connection: Connection = pipe[0]
        child_connection: Connection = pipe[1]
        self._process = self._context.Process(
            target=_serve, args=(child_connection, self._options), daemon=True
        )
        self._process.start()
        # Without this copy, the death of the child ends the pipe.
        child_connection.close()
        return connection

    def close(self) -> None:
        """Kill the child. Safe to call from another thread, which makes `chunk` fail."""
        process, self._process = self._process, None
        connection, self._connection = self._connection, None
        if process is not None:
            process.kill()
            process.join()
        if connection is not None:
            connection.close()
