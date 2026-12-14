"""Read one commit of an untrusted remote repository.

Nothing is ever checked out. The commit is fetched into an empty bare repository and its files are
read straight from the object database, so there are no hooks, no filters (LFS), no submodules, no
symbolic links to follow and no path that could leave a directory.

The server is as untrusted as the content. It can point Git to other hosts and send as much as it
likes, so connections are limited to one origin, and time, memory, disk and messages are bounded.
"""

import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import IO
from urllib.parse import urlsplit

from rankwise.ingest.errors import IngestError
from rankwise.ingest.formats import REPOSITORY_SUFFIXES, suffix_of
from rankwise.ingest.repository_uri import parse_repository_uri, resolve_public_addresses

logger = logging.getLogger(__name__)

_SHA = re.compile(rb"([0-9a-f]{40})\tHEAD")
# Trees can repeat each other, so a tiny download can list millions of files.
_MAX_TREE_ENTRIES = 200_000
_MAX_TREE_RECORD_BYTES = 8192
_WATCH_INTERVAL_SECONDS = 0.2
# For each process of Git. Downloading a pack of 350 MB took 90 MB.
_MAX_PROCESS_MEMORY_BYTES = 256 * 1024 * 1024
_MAX_ERROR_BYTES = 2000
# Nothing listens there, so whatever is sent to this proxy fails.
_DEAD_PROXY = "http://127.0.0.1:1"
_REGULAR_FILE_MODES = frozenset({b"100644", b"100755"})
_IGNORED_DIRECTORIES = frozenset({"node_modules", "vendor"})
_CONFIG = {
    "core.askPass": "",
    "credential.helper": "",
    # Also stops the dumb protocol from following alternates to another host.
    "http.followRedirects": "false",
    # Leave the download as one pack instead of inflating every object on disk.
    "transfer.unpackLimit": "1",
    "transfer.bundleURI": "false",
    "gc.auto": "0",
    "maintenance.auto": "false",
    # Stay below the memory limit, whatever the number of processors and the size of the pack.
    "pack.threads": "1",
    "core.packedGitWindowSize": "16m",
    "core.packedGitLimit": "64m",
    "core.deltaBaseCacheLimit": "32m",
    "core.bigFileThreshold": "16m",
}


@dataclass(frozen=True, slots=True)
class FetchLimits:
    timeout_seconds: float
    max_download_bytes: int
    max_files: int
    max_total_bytes: int
    max_file_bytes: int


@dataclass(frozen=True, slots=True)
class SourceFile:
    path: str
    content: bytes


@dataclass(frozen=True, slots=True)
class Remote:
    """Where Git connects to. Tests replace it with a local repository."""

    url: str
    protocol: str
    config: dict[str, str]


@dataclass(frozen=True, slots=True)
class _Blob:
    path: str
    sha: bytes
    size: int


class _GitFailedError(Exception):
    """Git exited with an error. Its output can name internals, so it only goes to the log."""


def resolve_remote(uri: str) -> Remote:
    """Validate the address again and pin the connection to the addresses that were checked.

    Without the pin, a second lookup by Git could return a private address (DNS rebinding).
    """
    repository = parse_repository_uri(uri)
    addresses = resolve_public_addresses(repository.host, repository.port)
    pin = f"{repository.host}:{repository.port}:{','.join(addresses)}"
    return Remote(repository.uri, "https", {"http.curloptResolve": pin})


class GitFetcher:
    def __init__(
        self, limits: FetchLimits, resolve: Callable[[str], Remote] = resolve_remote
    ) -> None:
        self._limits = limits
        self._resolve = resolve

    @contextmanager
    def open(self, uri: str, cancelled: threading.Event) -> Iterator["RemoteRepository"]:
        """Give access to a remote for at most the configured time."""
        with tempfile.TemporaryDirectory(
            prefix="rankwise-git-", ignore_cleanup_errors=True
        ) as directory:
            repository = RemoteRepository(
                self._resolve(uri), self._limits, Path(directory), cancelled
            )
            repository.initialise()
            yield repository


class RemoteRepository:
    def __init__(
        self, remote: Remote, limits: FetchLimits, directory: Path, cancelled: threading.Event
    ) -> None:
        self._remote = remote
        self._limits = limits
        self._directory = directory
        self._cancelled = cancelled
        self._deadline = time.monotonic() + limits.timeout_seconds

    def initialise(self) -> None:
        self._run("init", "--quiet", "--bare", "--template=", "--object-format=sha1", ".")

    def resolve_head(self) -> str:
        """Return the commit at the tip of the default branch."""
        try:
            output = self._run("ls-remote", "--quiet", "--", self._remote.url, "HEAD")
        except _GitFailedError as error:
            logger.warning("%s", error)
            raise IngestError(
                "The repository could not be read. Check that it exists, is public and that the "
                "URL does not redirect"
            ) from None
        match = _SHA.match(output)
        if match is None:
            raise IngestError("The repository has no commits")
        return match[1].decode()

    def fetch(self, commit_sha: str) -> None:
        """Download one commit without its history."""
        try:
            self._run(
                "fetch",
                "--quiet",
                "--depth=1",
                "--no-tags",
                "--no-recurse-submodules",
                "--no-write-fetch-head",
                "--",
                self._remote.url,
                commit_sha,
            )
        except _GitFailedError as error:
            logger.warning("%s", error)
            raise IngestError("The repository could not be downloaded") from None

    def read_files(self, commit_sha: str) -> list[SourceFile]:
        """Return the files worth indexing, in path order."""
        blobs = sorted(self._list_blobs(commit_sha), key=lambda blob: blob.path)
        files: list[SourceFile] = []
        with self._git("cat-file", "--batch", with_input=True) as (stdin, stdout):
            assert stdin is not None  # noqa: S101 - with_input is set
            for blob in blobs:
                stdin.write(blob.sha + b"\n")
                stdin.flush()
                stdout.readline()
                content = stdout.read(blob.size)
                if len(content) != blob.size or stdout.read(1) != b"\n":
                    raise _GitFailedError("cat-file ended early")
                files.append(SourceFile(blob.path, content))
            stdin.close()
        return files

    def _list_blobs(self, commit_sha: str) -> list[_Blob]:
        blobs: dict[str, _Blob] = {}
        total = 0
        with self._git("ls-tree", "-r", "-l", "-z", "--full-tree", commit_sha) as (_, stdout):
            for count, record in enumerate(_split_records(stdout), start=1):
                if count > _MAX_TREE_ENTRIES:
                    raise IngestError("The repository has too many files")
                blob = _parse_tree_record(record)
                if blob is None or blob.size > self._limits.max_file_bytes:
                    continue
                total += blob.size
                blobs[blob.path] = blob
                if len(blobs) > self._limits.max_files:
                    raise IngestError(
                        f"The repository has more than {self._limits.max_files} files to index"
                    )
                if total > self._limits.max_total_bytes:
                    raise IngestError("The repository has too much text to index")
        return list(blobs.values())

    def _run(self, *arguments: str) -> bytes:
        with self._git(*arguments) as (_, stdout):
            return stdout.read(64 * 1024)

    @contextmanager
    def _git(
        self, *arguments: str, with_input: bool = False
    ) -> Iterator[tuple[IO[bytes] | None, IO[bytes]]]:
        """Run Git under the watchdog. Its verdict replaces any error that the kill causes."""
        config = {**_CONFIG, **_only_origin(self._remote.url), **self._remote.config}
        options = [option for item in config.items() for option in ("-c", "=".join(item))]
        with (
            subprocess.Popen(  # noqa: S603 - fixed program, arguments follow `--`
                [*self._limited_git(), *options, *arguments],
                cwd=self._directory,
                env=self._environment(),
                stdin=subprocess.PIPE if with_input else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ) as process,
            _Watchdog(process, self._violation) as watchdog,
            _ErrorTail(process) as errors,
        ):
            assert process.stdout is not None  # noqa: S101 - a pipe was requested
            try:
                yield process.stdin, process.stdout
                # Output beyond what the caller wanted must not block the exit.
                process.stdout.close()
                status = process.wait()
            except BaseException:
                _kill(process)
                if process.stdin is not None:
                    # Closing flushes what the killed process did not read.
                    with suppress(OSError):
                        process.stdin.close()
                if watchdog.verdict is not None:
                    raise IngestError(watchdog.verdict) from None
                raise
            if watchdog.verdict is not None:
                raise IngestError(watchdog.verdict)
            if status != 0:
                # A limit of the system may have stopped Git before the watchdog looked.
                if violation := self._violation():
                    raise IngestError(violation)
                raise _GitFailedError(
                    f"git {arguments[0]} exited with {status}: "
                    f"{_without_address(errors.read_text(), self._remote.url)}"
                )

    def _limited_git(self) -> list[str]:
        """The command line up to Git's options. Its helpers inherit the limits."""
        git = shutil.which("git")
        if git is None:
            raise RuntimeError("git is not installed")
        command = [git]
        if sys.platform == "linux":
            prlimit = shutil.which("prlimit")
            if prlimit is None:
                raise RuntimeError("prlimit is not installed")
            # A little more than allowed, so that a file that reaches it is known to be too large.
            file_size = self._limits.max_download_bytes + 64 * 1024
            memory = _MAX_PROCESS_MEMORY_BYTES
            command = [prlimit, f"--as={memory}", f"--fsize={file_size}", "--core=0", "--", git]
        return command

    def _violation(self) -> str | None:
        if self._cancelled.is_set():
            return "Ingestion was interrupted"
        if time.monotonic() > self._deadline:
            return "The repository took too long to download"
        if _directory_size(self._directory) > self._limits.max_download_bytes:
            return "The repository is too large"
        return None

    def _environment(self) -> dict[str, str]:
        """Start from nothing, so no proxy, credential or user configuration can interfere."""
        kept = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR")
        return {
            **{name: os.environ[name] for name in kept if name in os.environ},
            "HOME": str(self._directory),
            "LC_ALL": "C",
            "GIT_ALLOW_PROTOCOL": self._remote.protocol,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CEILING_DIRECTORIES": str(self._directory.parent),
        }


def _without_address(text: str, url: str) -> str:
    """What Git itself said, fit for a log: no URL, no host and nothing that the server wrote."""
    lines = [line for line in text.splitlines() if not line.startswith("remote:")]
    text = re.sub(r"\w+://[^\s']+", "<url>", "\n".join(lines))
    host = urlsplit(url).hostname
    return text.replace(host, "<host>") if host else text


def _only_origin(url: str) -> dict[str, str]:
    """Let Git and its helpers connect to the origin of this URL and to nothing else.

    A server can name further addresses to download from. Git obeys a packfile URI even if
    `fetch.uriProtocols` is unset and it never offered to follow any.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return {}
    return {"http.proxy": _DEAD_PROXY, f"http.{parts.scheme}://{parts.netloc}/.proxy": ""}


class _ErrorTail:
    """Reads the error output while it is written and keeps the end, where the reason is."""

    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        assert process.stderr is not None  # noqa: S101 - a pipe was requested
        self._stream = process.stderr
        self._tail = b""
        self._thread = threading.Thread(target=self._drain, daemon=True)

    def __enter__(self) -> "_ErrorTail":
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._thread.join()

    def _drain(self) -> None:
        while block := self._stream.read1(64 * 1024):  # type: ignore[attr-defined]
            self._tail = (self._tail + block)[-_MAX_ERROR_BYTES:]

    def read_text(self) -> str:
        """Wait for the process to close its error output first."""
        self._thread.join()
        return self._tail.decode(errors="replace").strip()


class _Watchdog:
    """Kills a process as soon as a limit is exceeded, so that reads from it never hang."""

    def __init__(
        self, process: subprocess.Popen[bytes], find_violation: Callable[[], str | None]
    ) -> None:
        self.verdict: str | None = None
        self._process = process
        self._find_violation = find_violation
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._watch, daemon=True)

    def __enter__(self) -> "_Watchdog":
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stopped.set()
        self._thread.join()

    def _watch(self) -> None:
        while not self._stopped.wait(_WATCH_INTERVAL_SECONDS):
            self.verdict = self._find_violation()
            if self.verdict is not None:
                _kill(self._process)
                return


def _kill(process: subprocess.Popen[bytes]) -> None:
    """Kill Git together with the helpers it started, which share its pipes."""
    if process.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(  # noqa: S603
            ["taskkill", "/T", "/F", "/PID", str(process.pid)],  # noqa: S607
            capture_output=True,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    else:
        import signal

        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            return


def _directory_size(directory: Path) -> int:
    total = 0
    for parent, _, names in os.walk(directory):
        for name in names:
            try:
                total += os.lstat(os.path.join(parent, name)).st_size
            except OSError:
                # Git renames its temporary files while this runs.
                continue
    return total


def _split_records(stream: IO[bytes]) -> Iterator[bytes]:
    rest = b""
    while block := stream.read(64 * 1024):
        *records, rest = (rest + block).split(b"\0")
        yield from records
        if len(rest) > _MAX_TREE_RECORD_BYTES:
            raise IngestError("The repository has a path that is too long")


def _parse_tree_record(record: bytes) -> _Blob | None:
    """Parse `<mode> <type> <sha> <size>\\t<path>`; None if the entry is not to be indexed."""
    entry, _, raw_path = record.partition(b"\t")
    mode, kind, sha, size = entry.split()
    if mode not in _REGULAR_FILE_MODES or kind != b"blob":
        return None
    try:
        path = raw_path.decode()
    except UnicodeDecodeError:
        return None
    directories = PurePosixPath(path).parts[:-1]
    if (
        suffix_of(path) not in REPOSITORY_SUFFIXES
        or not path.isprintable()
        or not _IGNORED_DIRECTORIES.isdisjoint(directories)
        or ".." in directories
    ):
        return None
    return _Blob(path, sha, int(size))
