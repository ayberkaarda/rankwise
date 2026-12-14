"""Chunk untrusted files in a child process that can be killed.

A hostile file can keep a regular expression or a PDF reader busy for hours, exhaust memory, or
crash or take over a native parser. Threads cannot be stopped, so every file is handled by one
long-lived child without credentials, which is replaced when it misses its deadline, dies or
breaks the protocol.
"""

import json
import logging
import os
import subprocess
import sys
import threading
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import asdict, dataclass
from types import TracebackType
from typing import NoReturn, Self

from rankwise.ingest import wire
from rankwise.ingest.chunk import ChunkDraft
from rankwise.ingest.errors import InterruptedFileError, UnusableFileError
from rankwise.ingest.formats import ChunkingOptions
from rankwise.ingest.parser_process import EXHAUSTED

logger = logging.getLogger(__name__)

_COMMAND = (sys.executable, "-I", "-B", "-m", "rankwise.ingest.parser_process")
_START_TIMEOUT_SECONDS = 60
_UNUSABLE = "The file could not be processed"


@dataclass(frozen=True, slots=True)
class ChunkedFile:
    chunks: list[ChunkDraft]
    # Symbols and sections that are too large to store, and were left out.
    oversized: int
    # What the chunks took to transfer, which is close to what they take in memory.
    size_bytes: int


class _Child:
    """A running parser process and its pipes."""

    def __init__(self, command: Sequence[str]) -> None:
        self._process = subprocess.Popen(  # noqa: S603 - fixed program, no shell
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            # It could fill the log of the worker.
            stderr=subprocess.DEVNULL,
            env=_environment(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert self._process.stdin is not None  # noqa: S101 - a pipe was requested
        assert self._process.stdout is not None  # noqa: S101 - a pipe was requested
        self.requests = self._process.stdin
        self.replies = self._process.stdout

    def kill(self) -> None:
        """End the process. Whoever reads from or writes to it gets an error at once."""
        self._process.kill()

    def close(self) -> None:
        self.kill()
        self._process.wait()
        for pipe in (self.requests, self.replies):
            # Closing flushes what the killed process did not read.
            with suppress(OSError):
                pipe.close()


class _Deadline:
    """Kills the child when the time is up, whichever transfer it is in the middle of."""

    def __init__(self, child: _Child, seconds: float) -> None:
        self.expired = False
        self._child = child
        self._timer = threading.Timer(seconds, self._expire)
        self._timer.daemon = True

    def __enter__(self) -> Self:
        self._timer.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._timer.cancel()

    def _expire(self) -> None:
        self.expired = True
        self._child.kill()


class IsolatedChunker:
    """Blocking and not thread-safe: one job uses one instance from one thread at a time."""

    def __init__(
        self,
        options: ChunkingOptions,
        timeout_seconds: float,
        command: Sequence[str] = _COMMAND,
    ) -> None:
        self._options = options
        self._timeout = timeout_seconds
        self._command = (*command, json.dumps(asdict(options)))
        self._child: _Child | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def chunk(self, path: str, data: bytes) -> ChunkedFile:
        """Chunk one file.

        Raises `UnusableFileError` if the file is at fault, and `InterruptedFileError` after a
        timeout or the death of the process, which can have other reasons.
        """
        child = self._child or self._start()
        with _Deadline(child, self._timeout) as deadline:
            try:
                wire.write_frame(child.requests, path.encode())
                wire.write_frame(child.requests, data)
                child.requests.flush()
                result = self._receive(child, path)
            except wire.ProtocolError:
                self._reject_process()
            except (OSError, ValueError, EOFError) as error:
                # A ValueError comes from a pipe that `close` has closed.
                self.close()
                if deadline.expired:
                    logger.warning("chunking a file was stopped after %g s", self._timeout)
                    raise InterruptedFileError("The file took too long to process") from None
                logger.warning("the parser process failed on a file: %s", error)
                raise InterruptedFileError(_UNUSABLE) from None
            except UnusableFileError:
                if deadline.expired:
                    self.close()
                raise
        if deadline.expired:
            # It was killed just after its last message.
            self.close()
        return result

    def _receive(self, child: _Child, path: str) -> ChunkedFile:
        chunks: list[ChunkDraft] = []
        size = 0
        while True:
            reply, reply_size = wire.read_reply(child.replies)
            match reply:
                case wire.Chunk():
                    size += reply_size
                    # The process keeps these limits itself, unless it has been taken over.
                    if (
                        len(chunks) >= self._options.max_chunks
                        or size > self._options.max_output_bytes
                        or not reply.key.startswith(f"{path}#")
                    ):
                        self._reject_process()
                    chunks.append(
                        ChunkDraft(
                            key=reply.key,
                            path=path,
                            lang=reply.lang,
                            symbol=reply.symbol,
                            kind=reply.kind,
                            start_line=reply.start_line,
                            end_line=reply.end_line,
                            text=reply.text,
                            context_header=reply.context_header,
                        )
                    )
                case wire.Done():
                    return ChunkedFile(chunks, reply.oversized, size)
                case wire.Rejected():
                    if reply.cause:
                        logger.warning("chunking a file raised %s", reply.cause)
                    if reply.message == EXHAUSTED:
                        # What is left of its memory may not be enough for the next file.
                        self.close()
                    raise UnusableFileError(reply.message)
                case _:
                    self._reject_process()

    def _reject_process(self) -> NoReturn:
        logger.error("the parser process broke the protocol")
        self.close()
        raise UnusableFileError(_UNUSABLE)

    def _start(self) -> _Child:
        child = self._child = _Child(self._command)
        with _Deadline(child, _START_TIMEOUT_SECONDS):
            try:
                reply, _ = wire.read_reply(child.replies)
            except (OSError, ValueError, EOFError, wire.ProtocolError):
                self.close()
                raise InterruptedFileError(_UNUSABLE) from None
        if not isinstance(reply, wire.Ready):
            if isinstance(reply, wire.Rejected):
                logger.error("the parser process refused to start: %s", reply.cause)
            self.close()
            raise InterruptedFileError(_UNUSABLE)
        return child

    def close(self) -> None:
        """Kill the child. Safe to call from another thread, which makes `chunk` fail."""
        child, self._child = self._child, None
        if child is not None:
            child.close()


def _environment() -> dict[str, str]:
    """Only what Python needs to start. The worker's own environment holds the database URL."""
    kept = {name: os.environ[name] for name in ("SYSTEMROOT",) if name in os.environ}
    return kept | {"LC_ALL": "C.UTF-8"}
