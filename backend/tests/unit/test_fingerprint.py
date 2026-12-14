import hashlib
from pathlib import Path

import pytest

from rankwise.config import Settings
from rankwise.ingest import pipeline
from rankwise.ingest.demo import read_corpus
from rankwise.ingest.formats import ChunkingOptions, chunk_file
from rankwise.ingest.pipeline import CHUNKER_VERSION, fingerprint

DEMO_CORPUS = Path(__file__).parents[3] / "demo" / "corpus"

# Settings that cannot change which chunks a revision gets. Every other setting must change the
# fingerprint, so a new one fails the test below until it is on one of the two sides.
WITHOUT_EFFECT = {
    "database_url",
    "database_password_file",
    "access_token",
    "access_token_file",
    "session_cookie_secure",
    "embedding_model_dir",
    "health_timeout_seconds",
    "log_level",
    "allowed_hosts",
    "max_upload_bytes",
    "max_unfinished_jobs",
    "max_stored_upload_bytes",
    "max_concurrent_uploads",
    "upload_timeout_seconds",
    "statement_timeout_seconds",
    # A refused replacement stores no fingerprint.
    "max_index_chunks",
    "max_index_bytes",
    "max_unfinished_experiments",
    "demo_corpus_dir",
    "demo_golden_file",
    # Running out of time never completes a revision.
    "fetch_timeout_seconds",
    "parse_timeout_seconds",
    "job_timeout_seconds",
    "worker_poll_seconds",
    "worker_lease_seconds",
    "worker_max_attempts",
}


# Settings with this prefix apply to queries only.
CHANGES_OUTCOME = sorted(
    name
    for name in Settings.model_fields
    if name not in WITHOUT_EFFECT and not name.startswith("search_")
)


@pytest.mark.parametrize("name", CHANGES_OUTCOME)
def test_settings_that_change_the_outcome_change_the_fingerprint(name: str) -> None:
    settings = Settings()
    changed = settings.model_copy(update={name: getattr(settings, name) + 1})

    assert fingerprint("revision", changed) != fingerprint("revision", settings)


@pytest.mark.parametrize("name", sorted(WITHOUT_EFFECT))
def test_settings_without_effect_exist(name: str) -> None:
    assert name in Settings.model_fields


def test_revision_and_versions_are_part_of_the_fingerprint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings()
    seen = {fingerprint("a", settings), fingerprint("b", settings)}
    monkeypatch.setattr(pipeline, "CHUNKER_VERSION", CHUNKER_VERSION + 1)
    seen.add(fingerprint("a", settings))
    monkeypatch.setattr(pipeline, "MODEL_REVISION", "other")
    seen.add(fingerprint("a", settings))
    monkeypatch.setattr(pipeline, "version", lambda _package: "0")
    seen.add(fingerprint("a", settings))

    assert len(seen) == 5


def test_chunker_version_is_increased_when_the_output_changes() -> None:
    """If this fails, increase CHUNKER_VERSION and record the new digest next to it."""
    digest = hashlib.sha256()
    for file in read_corpus(DEMO_CORPUS)[1]:
        for chunk in chunk_file(file.path, file.content, ChunkingOptions()):
            digest.update(repr(chunk).encode())

    assert (CHUNKER_VERSION, digest.hexdigest()) == (
        2,
        "2446240f6c208079b5e259e2535f4d2c363020fd6bea4961fd32122fb6851fdf",
    )
