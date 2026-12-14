import os
import subprocess
import sys
import textwrap

import pytest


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
