"""The scenarios `w7_every_*` are what w7_coverage.py makes of the specification and the golden model today.

Bugs: a file changed by hand, so that a scenario expects what the RTL does; a model, a rule or a program that changed since; a program that the assembler builds otherwise.
"""
import pytest
import w7_coverage

from factory.testing import build_assembler, candidate_root


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    """Making them compares the rules with the model, in every pin and cycle or in every record of the trace, and fails if they differ."""
    return w7_coverage.files(build_assembler(candidate_root(), tmp_path_factory.mktemp("asm")), candidate_root())


def test_files_are_fresh(made):
    wrong = [name for name, text in made.items() if not (w7_coverage.ROOT / name).is_file() or (w7_coverage.ROOT / name).read_text() != text]
    assert not wrong, f"these differ from what test/top/w7_coverage.py makes: {wrong}"


def test_no_other_files(made):
    """A scenario that nobody makes any more would stay as it is for ever."""
    there = {str(path.relative_to(w7_coverage.ROOT)) for path in (w7_coverage.ROOT / w7_coverage.FOLDER).glob("w7_every_*")}
    assert there == set(made)
