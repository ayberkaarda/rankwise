from pathlib import Path

import yaml

from rankwise.config import Settings
from rankwise.ingest.demo import read_corpus
from rankwise.ingest.formats import ChunkingOptions, chunk_file

DEMO = Path(__file__).parents[3] / "demo"


def test_every_golden_label_is_produced_with_the_default_settings() -> None:
    settings = Settings()
    options = ChunkingOptions(settings.chunk_max_chars, settings.chunk_overlap, max_pdf_pages=1)
    golden = yaml.safe_load((DEMO / "golden" / "resilience.yaml").read_text(encoding="utf-8"))
    labels = {key for query in golden["queries"] for key in query["relevant_chunk_keys"]}

    keys: list[str] = []
    for file in read_corpus(DEMO / "corpus")[1]:
        lines = file.content.decode().split("\n")
        for chunk in chunk_file(file.path, file.content, options):
            assert chunk.text == "\n".join(lines[chunk.start_line - 1 : chunk.end_line])
            keys.append(chunk.key)

    assert labels
    assert labels - set(keys) == set()
    assert len(keys) == len(set(keys))
