"""What the parser process and the worker say to each other.

Messages are JSON behind a length. The worker does not trust the parser process, which may have
been taken over by the file it reads, so a reply is limited in size and checked field by field.
Nothing in it can run code, which an unpickled object could.
"""

import struct
from typing import IO, Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, model_validator

from rankwise.ingest.chunk import ChunkKind

MAX_KEY_BYTES = 2000
MAX_TEXT_CHARS = 100_000
MAX_HEADER_CHARS = 20_000
# Escaped control characters take six bytes, everything else at most four.
MAX_FRAME_BYTES = 6 * (MAX_TEXT_CHARS + MAX_HEADER_CHARS + 2 * MAX_KEY_BYTES) + 1024

_LENGTH = struct.Struct(">I")

# PostgreSQL cannot store NUL. Lone surrogates are no valid JSON text to begin with.
_Text = StringConstraints(pattern=r"^[^\x00]*$")


class ProtocolError(Exception):
    """The other side sent something that is not a valid message."""


class _Message(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class Ready(_Message):
    """The process has started."""

    type: Literal["ready"] = "ready"


class Chunk(_Message):
    """One chunk. The worker knows the path, so the process does not get to name one."""

    type: Literal["chunk"] = "chunk"
    key: Annotated[str, _Text, Field(min_length=1, max_length=MAX_KEY_BYTES)]
    lang: Annotated[str, _Text, Field(max_length=50)] | None
    symbol: Annotated[str, _Text, Field(max_length=MAX_KEY_BYTES)] | None
    kind: ChunkKind
    start_line: Annotated[int, Field(ge=1, lt=2**31)]
    end_line: Annotated[int, Field(ge=1, lt=2**31)]
    text: Annotated[str, _Text, Field(max_length=MAX_TEXT_CHARS)]
    context_header: Annotated[str, _Text, Field(max_length=MAX_HEADER_CHARS)]

    @model_validator(mode="after")
    def _check_lines(self) -> Self:
        if self.end_line < self.start_line:
            raise ValueError("end_line is before start_line")
        return self


class Done(_Message):
    """All chunks were sent. `oversized` symbols were left out."""

    type: Literal["done"] = "done"
    oversized: Annotated[int, Field(ge=0)] = 0


class Rejected(_Message):
    """The file cannot be chunked, and chunks sent before do not count."""

    type: Literal["rejected"] = "rejected"
    message: Annotated[str, StringConstraints(pattern=r"^[ -~]{1,200}$")]
    # For the log.
    cause: Annotated[str, StringConstraints(pattern=r"^[ -~]{0,200}$")] = ""


type Reply = Annotated[Ready | Chunk | Done | Rejected, Field(discriminator="type")]

_REPLY: TypeAdapter[Reply] = TypeAdapter(Reply)


def write_frame(stream: IO[bytes], data: bytes) -> None:
    stream.write(_LENGTH.pack(len(data)))
    stream.write(data)


def read_frame(stream: IO[bytes], max_bytes: int) -> bytes:
    """Read one frame. Raises `ProtocolError` if it is too large and `EOFError` if it is cut off."""
    (length,) = _LENGTH.unpack(_read_exactly(stream, _LENGTH.size))
    if length > max_bytes:
        raise ProtocolError(f"a frame of {length} bytes is larger than {max_bytes}")
    return _read_exactly(stream, length)


def _read_exactly(stream: IO[bytes], size: int) -> bytes:
    data = stream.read(size)
    if len(data) != size:
        raise EOFError("the stream ended early")
    return data


def write_reply(stream: IO[bytes], reply: Reply) -> None:
    write_frame(stream, reply.model_dump_json().encode())


def read_reply(stream: IO[bytes]) -> tuple[Reply, int]:
    """Return a validated message and its size in bytes."""
    data = read_frame(stream, MAX_FRAME_BYTES)
    try:
        return _REPLY.validate_json(data), len(data)
    except ValueError:
        raise ProtocolError("a message is not valid") from None
