"""The guard on commits: throwaway repositories and keys."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from factory.env import ToolError
from factory.loop.guard import check_commits, check_diff
from factory.loop.workspace import Diff, git
from factory.tests.test_loop_support import commit, repo, write


def make_key(folder: Path, name: str) -> Path:
    path = folder / name
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", path], check=True)
    return path


def signer_line(key: Path, who: str = "han@example.com") -> str:
    return f"{who} {key.with_suffix('.pub').read_text()}"


def signed(repo: Path, key: Path, message: str = "signed") -> str:
    git(repo, "add", "-A")
    git(repo, "-c", "gpg.format=ssh", "-c", f"user.signingKey={key}", "commit", "-q", "-S", "-m", message)
    return git(repo, "rev-parse", "HEAD").strip()


@pytest.fixture
def han(tmp_path: Path) -> Path:
    return make_key(tmp_path, "han")


@pytest.fixture
def base(repo: Path, han: Path) -> str:
    """The trusted commit, in which Han's key is enrolled."""
    write(repo, "factory/allowed_signers", "# keys\n" + signer_line(han))
    return commit(repo, "Enrol Han")


def ok(repo: Path, base: str, head: str = "HEAD") -> bool:
    return all(r.ok for r in check_commits(repo, base, head))


def test_ordinary_work_needs_no_signature(repo: Path, base: str) -> None:
    write(repo, "tools/a.py", "new\n")
    commit(repo)
    assert ok(repo, base) and len(check_commits(repo, base, "HEAD")) == 1


def test_protected_change_needs_hans_signature(repo: Path, base: str, han: Path) -> None:
    write(repo, "oracle/judge.py", "new\n")
    signed(repo, han)
    assert ok(repo, base)
    write(repo, "oracle/judge.py", "newer\n")
    bad = commit(repo)
    (report,) = [r for r in check_commits(repo, base, "HEAD") if not r.ok]
    assert report.commit == bad and report.protected == ["oracle/judge.py"]


def test_a_later_signature_does_not_cover_an_earlier_commit(repo: Path, base: str, han: Path) -> None:
    write(repo, "oracle/judge.py", "sneaky\n")
    commit(repo)
    write(repo, "oracle/other.py", "fine\n")
    signed(repo, han)
    assert not ok(repo, base)


def test_changing_and_restoring_still_needs_signatures(repo: Path, base: str) -> None:
    old = (repo / "oracle/judge.py").read_text()
    for text in ("temporary\n", old):
        write(repo, "oracle/judge.py", text)
        commit(repo)
    assert [r.ok for r in check_commits(repo, base, "HEAD")] == [False, False]


def test_a_strangers_key_is_rejected(repo: Path, base: str, tmp_path: Path) -> None:
    write(repo, "oracle/judge.py", "new\n")
    signed(repo, make_key(tmp_path, "stranger"))
    assert not ok(repo, base)


def test_enrolling_a_key_in_the_same_change_does_not_help(repo: Path, base: str, han: Path, tmp_path: Path) -> None:
    stranger = make_key(tmp_path, "stranger")
    write(repo, "factory/allowed_signers", signer_line(han) + signer_line(stranger, "eve@example.com"))
    signed(repo, stranger)
    write(repo, "oracle/judge.py", "new\n")
    signed(repo, stranger)
    assert [r.ok for r in check_commits(repo, base, "HEAD")] == [False, False]


def test_han_may_change_the_signers(repo: Path, base: str, han: Path, tmp_path: Path) -> None:
    write(repo, "factory/allowed_signers", signer_line(han) + signer_line(make_key(tmp_path, "second"), "two@example.com"))
    signed(repo, han)
    assert ok(repo, base)


def test_an_empty_signers_list_rejects_everything(repo: Path, han: Path) -> None:
    base = git(repo, "rev-parse", "HEAD").strip()  # the shipped file holds only comments
    write(repo, "oracle/judge.py", "new\n")
    signed(repo, han)
    assert not ok(repo, base)


def test_a_missing_signers_file_rejects(repo: Path, base: str, han: Path) -> None:
    (repo / "factory/allowed_signers").unlink()
    without = signed(repo, han)
    write(repo, "oracle/judge.py", "new\n")
    signed(repo, han)
    assert not ok(repo, without)


def test_a_tampered_commit_is_rejected(repo: Path, base: str, han: Path) -> None:
    write(repo, "oracle/judge.py", "agreed\n")
    good = signed(repo, han)
    write(repo, "oracle/judge.py", "swapped\n")
    git(repo, "add", "-A")
    tree = git(repo, "write-tree").strip()
    raw = git(repo, "cat-file", "commit", good)
    forged = git(repo, "hash-object", "-t", "commit", "-w", "--stdin", stdin=raw.replace(raw.split()[1], tree, 1).encode()).strip()
    assert ok(repo, base, good) and not ok(repo, base, forged)


def test_rules_come_from_the_base(repo: Path, base: str) -> None:
    write(repo, "factory/policy.yaml", "protected: [nothing]\n")
    commit(repo)
    write(repo, "oracle/judge.py", "new\n")
    commit(repo)
    assert [r.ok for r in check_commits(repo, base, "HEAD")] == [False, False]


def test_local_configuration_cannot_fake_a_signature(repo: Path, base: str, han: Path, tmp_path: Path) -> None:
    always = tmp_path / "always-good"
    always.write_text('#!/bin/sh\necho "Good \\"git\\" signature for han with ED25519 key x"\nexit 0\n')
    always.chmod(0o755)
    git(repo, "config", "gpg.ssh.program", str(always))
    write(repo, "oracle/judge.py", "new\n")
    commit(repo)
    assert not ok(repo, base)


@pytest.mark.parametrize("path", ["Oracle/x.py", "src/.gitattributes", "CLAUDE.md", "tools/conftest.py"])
def test_protected_names_in_any_spelling(repo: Path, base: str, path: str) -> None:
    blob = git(repo, "hash-object", "-w", "--stdin", stdin=b"x\n").strip()
    git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},{path}")
    git(repo, "commit", "-q", "-m", "x")
    assert not ok(repo, base)


def test_rename_out_of_a_protected_folder_counts(repo: Path, base: str) -> None:
    git(repo, "mv", "oracle/judge.py", "tools/judge.py")
    git(repo, "commit", "-q", "-m", "move")
    assert not ok(repo, base)


# Merges


def diverge(repo: Path, base: str) -> None:
    git(repo, "switch", "-q", "-c", "work", base)
    write(repo, "tools/a.py", "work\n")
    commit(repo, "work")
    git(repo, "switch", "-q", "main")
    write(repo, "docs/info.md", "# News\n")
    commit(repo, "main moves")


def test_a_clean_merge_needs_no_signature(repo: Path, base: str) -> None:
    diverge(repo, base)
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "work")
    assert ok(repo, base) and len(check_commits(repo, base, "HEAD")) == 3


def test_a_merge_cannot_smuggle_a_change(repo: Path, base: str, han: Path) -> None:
    diverge(repo, base)
    git(repo, "merge", "-q", "--no-ff", "--no-commit", "work")
    write(repo, "oracle/judge.py", "smuggled\n")
    commit(repo, "merge")
    assert [r.protected for r in check_commits(repo, base, "HEAD") if not r.ok] == [["oracle/judge.py"]]


def test_a_merge_cannot_undo_a_signed_change(repo: Path, base: str, han: Path) -> None:
    diverge(repo, base)
    write(repo, "oracle/judge.py", "stricter\n")
    signed(repo, han)
    git(repo, "merge", "-q", "--no-ff", "--no-commit", "work")
    write(repo, "oracle/judge.py", "strict = True\n")  # back to what one parent has
    commit(repo, "merge")
    assert not ok(repo, base)


def test_a_resolved_conflict_in_a_protected_file_needs_a_signature(repo: Path, base: str, han: Path) -> None:
    write(repo, "oracle/judge.py", "one\n")
    signed(repo, han)
    git(repo, "switch", "-q", "-c", "work", base)
    write(repo, "oracle/judge.py", "two\n")
    signed(repo, han)
    git(repo, "merge", "main", ok=(1,))
    write(repo, "oracle/judge.py", "both\n")
    commit(repo, "merge")
    assert [r.ok for r in check_commits(repo, base, "HEAD")].count(False) == 1


def test_an_octopus_merge_is_compared_with_its_first_parent(repo: Path, base: str, han: Path) -> None:
    for name, path in (("a", "tools/x.py"), ("b", "oracle/y.py")):
        git(repo, "switch", "-q", "-c", name, base)
        write(repo, path, "x\n")
        signed(repo, han)
    git(repo, "switch", "-q", "main")
    write(repo, "docs/info.md", "# News\n")
    commit(repo)
    git(repo, "merge", "-q", "-m", "octopus", "a", "b")
    assert not ok(repo, base)


# Cannot check


@pytest.mark.parametrize(("base_ref", "head"), [("no-such", "HEAD"), ("HEAD", "no-such"), ("HEAD", "HEAD~1"), ("0" * 40, "HEAD")])
def test_unusable_revisions_raise(repo: Path, base: str, base_ref: str, head: str) -> None:
    with pytest.raises(ToolError):
        check_commits(repo, base_ref, head)


def test_a_base_without_rules_raises(repo: Path, base: str) -> None:
    write(repo, "factory/policy.yaml", "protected: []\n")
    empty = commit(repo)
    with pytest.raises(ToolError, match="no protected paths"):
        check_commits(repo, empty, "HEAD")


# The loop's own use


def diff_of(tmp_path: Path, *paths: str) -> Diff:
    return Diff(added=list(paths), snapshot=tmp_path)


def judge(tmp_path: Path, *paths: str, verifier: bool = False):
    allowed = ["test/asm", "formal/**"] if verifier else ["src/**"]
    existing = ["src/Pins.v", "oracle/a.py", "src/deep/x.v"]
    return check_diff(diff_of(tmp_path, *paths), allowed, ["oracle/**", "test/**", "formal/**", ".git*", "**/.git*"], existing, verifier=verifier)


@pytest.mark.parametrize("path", ["src/pins.v", "src/Deep/y.v", "SRC/z.v", "src/PINS.V"])
def test_case_variants_of_existing_paths_collide(tmp_path: Path, path: str) -> None:
    assert "CASE_COLLISION" in [f.code for f in judge(tmp_path, path).findings]


def test_two_new_files_may_not_collide_either(tmp_path: Path) -> None:
    assert [f.code for f in judge(tmp_path, "src/new.v", "src/New.v").findings] == ["CASE_COLLISION"]


def test_allowed_paths(tmp_path: Path) -> None:
    assert judge(tmp_path, "src/new.v", "src/deep/y.v").ok
    assert not judge(tmp_path).ok


def test_verifier_reaches_only_its_own_protected_paths(tmp_path: Path) -> None:
    assert judge(tmp_path, "test/asm/test_a.py", "formal/p.sv", verifier=True).ok
    for path in ("test/other/test_a.py", "oracle/b.py", "src/new.v", "test/asm/.gitattributes", "formal/.git/config"):
        assert not judge(tmp_path, path, verifier=True).ok, path
