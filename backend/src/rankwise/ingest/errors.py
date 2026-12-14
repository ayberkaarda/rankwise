class IngestError(Exception):
    """An expected failure. The message is shown to the user, so it must not leak internals."""


class UnusableFileError(IngestError):
    """One file cannot be chunked. Fatal for a document, skipped in a repository."""
