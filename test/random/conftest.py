import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import w10_run  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def w10_folder(tmp_path_factory):
    """The benches are built once, here. A build that fails is remembered, and every test then fails with its message."""
    w10_run.FOLDER[:] = [tmp_path_factory.mktemp("w10")]
