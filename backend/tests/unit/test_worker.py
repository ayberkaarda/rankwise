import asyncio
import os
import subprocess
import sys
import textwrap

import pytest

from rankwise.ingest.worker import _work_once, work


async def test_waiting_experiments_get_a_turn_under_continuous_ingestion() -> None:
    jobs: list[str] = []

    async def ingest() -> bool:
        if len(jobs) >= 8:
            pytest.fail("ingestion kept running after the second experiment was due")
        jobs.append("ingestion")
        return True

    async def experiment() -> bool:
        jobs.append("experiment")
        if jobs.count("experiment") == 2:
            raise asyncio.CancelledError("finished testing")
        return True

    with pytest.raises(asyncio.CancelledError, match=r"finished testing"):
        await work([ingest, experiment], poll_seconds=0)

    assert jobs == ["ingestion", "ingestion", "ingestion", "experiment"] * 2


@pytest.mark.parametrize(
    ("streak", "ingestion_ready", "experiment_ready", "expected_calls", "expected_streak"),
    [
        (0, False, True, ["ingestion", "experiment"], 0),
        (3, True, False, ["experiment", "ingestion"], 1),
        (3, False, False, ["experiment", "ingestion"], None),
    ],
)
async def test_worker_falls_back_to_the_other_queue(
    streak: int,
    ingestion_ready: bool,
    experiment_ready: bool,
    expected_calls: list[str],
    expected_streak: int | None,
) -> None:
    calls: list[str] = []

    async def ingest() -> bool:
        calls.append("ingestion")
        return ingestion_ready

    async def experiment() -> bool:
        calls.append("experiment")
        return experiment_ready

    assert await _work_once([ingest, experiment], streak) == expected_streak
    assert calls == expected_calls


@pytest.mark.skipif(
    sys.platform != "linux" or os.environ.get("USER") == "root",
    reason="needs /proc and a user that cannot read everything",
)
@pytest.mark.parametrize("hidden", [False, True])
def test_children_cannot_read_the_environment_of_the_worker(hidden: bool) -> None:
    worker = f"""
        import subprocess, sys
        from rankwise.ingest.worker import _hide_environment
        if {hidden}:
            _hide_environment()
        child = "import os; print(open(f'/proc/{{os.getppid()}}/environ').read())"
        subprocess.run([sys.executable, "-c", child], env={{}})
    """

    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", textwrap.dedent(worker)],
        env={"RANKWISE_DATABASE_URL": "secret-url"},
        capture_output=True,
        text=True,
        check=True,
    )

    assert ("secret-url" in result.stdout) is not hidden
    assert ("PermissionError" in result.stderr) is hidden
