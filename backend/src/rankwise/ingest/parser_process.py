"""The process that reads untrusted files: `python -I -m rankwise.ingest.parser_process OPTIONS`.

It gets paths and contents on standard input and answers on standard output, as `wire` defines it.
On Linux it cannot do anything else: see `sandbox`.
"""

import contextlib
import encodings
import importlib
import json
import logging
import os
import pkgutil
import sys
from types import ModuleType
from typing import IO

import pypdf

from rankwise.ingest import wire
from rankwise.ingest.errors import UnusableFileError
from rankwise.ingest.formats import ChunkingOptions, chunk_file
from rankwise.ingest.sandbox import SandboxError, restrict_process

_MEMORY_LIMIT_BYTES = 1024**3
# Distinguishes a process that gave up for lack of memory from one that crashed.
EXHAUSTED = "The file is too complex to process"


def _limit_resources() -> None:
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (_MEMORY_LIMIT_BYTES, _MEMORY_LIMIT_BYTES))
        for limit in (resource.RLIMIT_NPROC, resource.RLIMIT_FSIZE, resource.RLIMIT_CORE):
            resource.setrlimit(limit, (0, 0))
        # If the container runs out of memory, this process has to go and not the worker.
        with contextlib.suppress(OSError), open("/proc/self/oom_score_adj", "w") as file:
            file.write("1000")


def _load_everything() -> None:
    """Import now what the parsers would import once a file needs it, when it is too late."""
    packages: tuple[ModuleType, ...] = (pypdf, encodings)
    for package in packages:
        for module in pkgutil.walk_packages(package.__path__, f"{package.__name__}."):
            # Some need an optional package, and some codecs exist on Windows only.
            with contextlib.suppress(ImportError):
                importlib.import_module(module.name)


def _answer(sink: IO[bytes], path: str, data: bytes, options: ChunkingOptions) -> None:
    oversized = 0
    message = cause = ""
    try:
        oversized = _send_chunks(sink, path, data, options)
    except UnusableFileError as error:
        message = str(error)
    except (MemoryError, RecursionError) as error:
        message, cause = EXHAUSTED, type(error).__name__
    except OSError:
        # The worker is gone.
        raise
    except Exception as error:
        message, cause = "The file could not be processed", type(error).__name__
    # Built only now that the exception is gone, which held on to everything that filled the memory.
    # Without any left, this would end the process instead of raising an error.
    verdict = (
        wire.Rejected(message=message, cause=cause) if message else wire.Done(oversized=oversized)
    )
    wire.write_reply(sink, verdict)
    sink.flush()


def _send_chunks(sink: IO[bytes], path: str, data: bytes, options: ChunkingOptions) -> int:
    """Send the chunks while they are produced, and return how many were too large to send."""
    oversized = 0
    for draft in chunk_file(path, data, options):
        if (
            len(draft.key.encode()) > wire.MAX_KEY_BYTES
            or len(draft.text) > wire.MAX_TEXT_CHARS
            or len(draft.context_header) > wire.MAX_HEADER_CHARS
        ):
            oversized += 1
            continue
        chunk = wire.Chunk(
            key=draft.key,
            lang=draft.lang,
            symbol=draft.symbol,
            kind=draft.kind,
            start_line=draft.start_line,
            end_line=draft.end_line,
            text=draft.text,
            context_header=draft.context_header,
        )
        wire.write_reply(sink, chunk)
    return oversized


def main() -> None:
    options = ChunkingOptions(**json.loads(sys.argv[1]))
    source = sys.stdin.buffer
    # Anything a library prints must not end up between the messages.
    sink = os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    logging.disable(logging.CRITICAL)
    _load_everything()
    _limit_resources()
    try:
        restrict_process()
    except SandboxError as error:
        # Better no result than an unrestricted parser. The worker puts the cause into its log.
        wire.write_reply(sink, wire.Rejected(message="No sandbox", cause=str(error)[:200]))
        sink.flush()
        return

    wire.write_reply(sink, wire.Ready())
    sink.flush()
    while True:
        try:
            path = wire.read_frame(source, wire.MAX_FRAME_BYTES).decode()
        except EOFError:
            # The worker closed the pipe, which is how it ends this process.
            return
        _answer(sink, path, wire.read_frame(source, sys.maxsize), options)


if __name__ == "__main__":
    main()
