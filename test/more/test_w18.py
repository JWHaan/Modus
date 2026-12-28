"""W18 is done only when its programs exist. What they must be is judged by test/surprise and by the scenarios."""
import pytest

from factory.testing import candidate_root


@pytest.mark.parametrize("name", ["can_send", "can_receive"])
def test_the_program_is_there(name):
    for ending in ("asm", "hex", "cert.json"):
        assert (candidate_root() / f"programs/{name}.{ending}").is_file(), f"programs/{name}.{ending} is missing"
