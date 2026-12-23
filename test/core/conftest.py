import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import w5_rtl  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def build_folder(tmp_path_factory):
    """The simulations are built once, here. A build that fails is remembered, and every test then fails with its message."""
    w5_rtl.BUILD[:] = [tmp_path_factory.mktemp("build")]
