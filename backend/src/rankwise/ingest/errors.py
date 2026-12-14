from rankwise.errors import JobError


class IngestError(JobError):
    """An expected failure of an ingestion. The messages are fixed texts with limits in them."""

    loggable = True


class UnusableFileError(IngestError):
    """This file can never be chunked. Fatal for a document, skipped in a repository."""


class InterruptedFileError(IngestError):
    """Chunking this file was cut short, perhaps only because the machine was busy."""
