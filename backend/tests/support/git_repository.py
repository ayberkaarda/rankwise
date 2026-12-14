import os
import subprocess
from pathlib import Path

from rankwise.ingest.git import Remote


class GitRepository:
    """A local repository that takes the place of a remote one."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        directory.mkdir()
        self.git("init", "--quiet", "--initial-branch=main")

    def git(self, *arguments: str, stdin: bytes = b"") -> str:
        return self.git_bytes(*arguments, stdin=stdin).decode().strip()

    def git_bytes(self, *arguments: str, stdin: bytes = b"") -> bytes:
        identity = ["-c", "user.name=Test", "-c", "user.email=test@example.com"]
        isolated = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        result = subprocess.run(  # noqa: S603
            ["git", *identity, *arguments],  # noqa: S607
            cwd=self.directory,
            env={**os.environ, **isolated},
            input=stdin,
            capture_output=True,
            check=True,
        )
        return result.stdout

    def add(self, path: str, content: bytes, mode: str = "100644") -> None:
        """Stage an entry without a file, so links work on every operating system."""
        sha = self.git("hash-object", "-w", "--stdin", stdin=content)
        self.git("update-index", "--add", "--cacheinfo", f"{mode},{sha},{path}")

    def commit(self, files: dict[str, bytes] | None = None) -> str:
        for path, content in (files or {}).items():
            self.add(path, content)
        self.git("commit", "--quiet", "--allow-empty", "--message=Change")
        return self.git("rev-parse", "HEAD")

    def resolve(self, _uri: str) -> Remote:
        """Stands in for `resolve_remote`."""
        return Remote(self.directory.as_uri(), "file", {})
