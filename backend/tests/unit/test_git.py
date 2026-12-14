import os
import sys
import threading
from dataclasses import replace
from pathlib import Path

import pytest

from rankwise.ingest import git
from rankwise.ingest.errors import IngestError
from rankwise.ingest.git import FetchLimits, GitFetcher, Remote, SourceFile
from tests.support.git_repository import GitRepository
from tests.support.git_server import git_server, plain_http, second_origin

LIMITS = FetchLimits(
    timeout_seconds=60,
    max_download_bytes=50 * 1024 * 1024,
    max_files=100,
    max_total_bytes=1024 * 1024,
    max_file_bytes=1000,
)
URI = "https://example.com/owner/repo"

linux_only = pytest.mark.skipif(
    sys.platform != "linux", reason="resource limits are set on Linux only"
)


@pytest.fixture
def repository(tmp_path: Path) -> GitRepository:
    return GitRepository(tmp_path / "remote")


def _read(repository: GitRepository, limits: FetchLimits = LIMITS) -> tuple[str, list[SourceFile]]:
    with GitFetcher(limits, repository.resolve).open(URI, threading.Event()) as remote:
        sha = remote.resolve_head()
        remote.fetch(sha)
        return sha, remote.read_files(sha)


def _read_from(url: str, limits: FetchLimits = LIMITS) -> tuple[str, list[SourceFile]]:
    with GitFetcher(limits, lambda _uri: plain_http(url)).open(URI, threading.Event()) as remote:
        sha = remote.resolve_head()
        remote.fetch(sha)
        return sha, remote.read_files(sha)


def test_reads_the_indexable_files_of_the_head_commit(repository: GitRepository) -> None:
    repository.commit({"old.py": b"old"})
    sha = repository.commit(
        {
            "old.py": b"new",
            "src/a b/ü.go": b"package a\n",
            "README.md": b"# Title\n",
            "empty.txt": b"",
            "logo.png": b"binary",
            "node_modules/x/index.ts": b"x",
            "vendor/y/y.go": b"y",
        }
    )

    found, files = _read(repository)

    assert found == sha
    assert files == [
        SourceFile("README.md", b"# Title\n"),
        SourceFile("empty.txt", b""),
        SourceFile("old.py", b"new"),
        SourceFile("src/a b/ü.go", b"package a\n"),
    ]


def test_links_submodules_and_large_files_are_left_out(repository: GitRepository) -> None:
    sha = repository.commit({"kept.md": b"kept", "large.md": b"x" * 1001})
    repository.add("link.md", b"/etc/passwd", mode="120000")
    repository.git("update-index", "--add", "--cacheinfo", f"160000,{sha},module.md")
    repository.add(".gitmodules", b'[submodule "m"]\npath = module.md\nurl = file:///etc\n')
    repository.commit()

    assert [file.path for file in _read(repository)[1]] == ["kept.md"]


def test_filters_and_attributes_have_no_effect(repository: GitRepository) -> None:
    repository.commit({".gitattributes": b"*.md filter=lfs text eol=crlf\n", "a.md": b"a\nb\n"})

    assert _read(repository)[1] == [SourceFile("a.md", b"a\nb\n")]


def test_empty_repository(repository: GitRepository) -> None:
    with pytest.raises(IngestError, match="no commits"):
        _read(repository)


@pytest.mark.parametrize(
    ("limits", "message"),
    [
        (replace(LIMITS, max_files=1), "more than 1 files"),
        (replace(LIMITS, max_total_bytes=5), "too much text"),
        (replace(LIMITS, max_download_bytes=1), "too large"),
        (replace(LIMITS, timeout_seconds=0), "too long to download"),
    ],
)
def test_limits(
    repository: GitRepository,
    limits: FetchLimits,
    message: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Local commands end sooner than the usual interval.
    monkeypatch.setattr(git, "_WATCH_INTERVAL_SECONDS", 0.001)
    repository.commit({"a.md": b"1234", "b.md": b"1234"})

    with pytest.raises(IngestError, match=message):
        _read(repository, limits)


def test_tree_that_repeats_itself_is_refused(
    repository: GitRepository, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(git, "_MAX_TREE_ENTRIES", 1000)
    blob = repository.git("hash-object", "-w", "--stdin", stdin=b"x")
    tree = repository.git("mktree", stdin=f"100644 blob {blob}\tf.bin\n".encode())
    for _ in range(12):
        entries = "".join(f"040000 tree {tree}\t{name}\n" for name in "abcd")
        tree = repository.git("mktree", stdin=entries.encode())
    commit = repository.git("commit-tree", tree, "-m", "bomb")
    repository.git("update-ref", "refs/heads/main", commit)

    with pytest.raises(IngestError, match="too many files"):
        _read(repository)


def test_cancelling_stops_git(repository: GitRepository, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(git, "_WATCH_INTERVAL_SECONDS", 0.001)
    cancelled = threading.Event()
    cancelled.set()

    with (
        pytest.raises(IngestError, match="interrupted"),
        GitFetcher(LIMITS, repository.resolve).open(URI, cancelled) as remote,
    ):
        remote.resolve_head()


def test_other_protocols_are_refused_by_git_itself(
    repository: GitRepository, caplog: pytest.LogCaptureFixture
) -> None:
    repository.commit({"a.md": b"a"})

    def resolve(_uri: str) -> Remote:
        return Remote(repository.directory.as_uri(), "https", {})

    with (
        pytest.raises(IngestError, match="could not be read") as error,
        GitFetcher(LIMITS, resolve).open(URI, threading.Event()) as remote,
    ):
        remote.resolve_head()

    assert "git ls-remote exited with " in caplog.text
    assert "transport 'file' not allowed" not in caplog.text
    assert repository.directory.name not in str(error.value)


def test_the_connection_is_pinned_to_the_checked_addresses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(git, "resolve_public_addresses", lambda _host, _port: ["1.2.3.4", "::5"])

    remote = git.resolve_remote("https://example.com/a/b")

    assert remote == Remote(
        "https://example.com/a/b", "https", {"http.curloptResolve": "example.com:443:1.2.3.4,::5"}
    )


def test_plain_server_is_read(repository: GitRepository) -> None:
    """The control for the tests below: the server works when it behaves."""
    sha = repository.commit({"a.md": b"a"})

    with git_server(repository) as url:
        found, files = _read_from(url)

    assert (found, files) == (sha, [SourceFile("a.md", b"a")])


def test_server_cannot_send_git_to_another_origin(repository: GitRepository) -> None:
    """Git follows a packfile URI even if it did not ask for one, so configuration cannot help."""
    repository.commit({"a.md": b"a"})
    visits: list[str] = []

    with (
        second_origin(visits) as other,
        git_server(repository, pack_uri=f"{other}/stolen.pack") as url,
        pytest.raises(IngestError, match="could not be downloaded"),
    ):
        _read_from(url)

    assert visits == []


def test_long_error_output_is_not_kept(
    repository: GitRepository, caplog: pytest.LogCaptureFixture
) -> None:
    repository.commit({"a.md": b"a"})

    with (
        git_server(repository, messages=b"flood\n" * 1_000_000, broken=True) as url,
        pytest.raises(IngestError, match="could not be downloaded"),
    ):
        _read_from(url)

    assert "git fetch exited with " in caplog.text
    assert "flood" not in caplog.text


@linux_only
def test_too_large_a_file_is_stopped_by_the_system(
    repository: GitRepository, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The watchdog looks at intervals, in which a fast server can send a lot."""
    monkeypatch.setattr(git, "_WATCH_INTERVAL_SECONDS", 60)
    repository.commit({"a.txt": os.urandom(3_000_000)})

    with git_server(repository) as url, pytest.raises(IngestError, match="too large"):
        _read_from(url, replace(LIMITS, max_download_bytes=1_000_000))


@pytest.fixture
def probe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Replaces Git by a script and returns what it prints."""
    program = tmp_path / "bin" / "git"
    program.parent.mkdir()
    program.write_text("#!/bin/sh\nulimit -v\nulimit -f\nreadlink /proc/self/fd/2\n")
    program.chmod(0o700)
    monkeypatch.setenv("PATH", f"{program.parent}:{os.environ['PATH']}")
    remote = git.RemoteRepository(
        Remote("file:///x", "file", {}), LIMITS, tmp_path, threading.Event()
    )
    return remote._run("anything").decode()


@linux_only
def test_git_has_limited_memory_and_file_size_and_discards_stderr(probe: str) -> None:
    memory_kib, file_blocks, errors = probe.split()

    assert int(memory_kib) <= 256 * 1024
    assert int(file_blocks) * 512 <= 2 * LIMITS.max_download_bytes
    assert errors == "/dev/null"


@pytest.mark.parametrize("command", ["ls-remote", "fetch"])
def test_the_address_and_the_words_of_the_server_stay_out_of_the_log(
    command: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
) -> None:
    errors = (
        f"fatal: unable to access '{URI}'\n"
        "remote: private words\n"
        "fatal: remote error: private failure\n"
        "detail on a second line\n"
    )
    child = f"import sys; sys.stderr.write({errors!r}); sys.exit(128)"
    remote = git.RemoteRepository(Remote(URI, "https", {}), LIMITS, tmp_path, threading.Event())
    monkeypatch.setattr(remote, "_limited_git", lambda: [sys.executable, "-c", child])

    if command == "ls-remote":
        with pytest.raises(IngestError, match=r"could not be read"):
            remote.resolve_head()
    else:
        with pytest.raises(IngestError, match=r"could not be downloaded"):
            remote.fetch("a" * 40)

    assert caplog.messages == [f"git {command} exited with 128"]
    assert capfd.readouterr().err == ""
