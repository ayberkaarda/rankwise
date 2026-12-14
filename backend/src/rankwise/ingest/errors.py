class IngestError(Exception):
    """An expected failure. The message is shown to the user, so it must not leak internals."""


class UnusableFileError(IngestError):
    """This file can never be chunked. Fatal for a document, skipped in a repository."""


class InterruptedFileError(IngestError):
    """Chunking this file was cut short, perhaps only because the machine was busy."""
