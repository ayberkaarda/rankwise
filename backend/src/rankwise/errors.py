"""Imports nothing, because the isolated parser process loads it too."""


class JobError(Exception):
    """An expected failure. The message is shown to the user, so it must not leak internals."""
