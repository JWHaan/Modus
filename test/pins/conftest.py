import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import w6_rtl  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def build_folder(tmp_path_factory):
    """Each simulation is built once, here. A build that fails is remembered, and every test that needs it fails with its message."""
    w6_rtl.BUILD[:] = [tmp_path_factory.mktemp("build")]
