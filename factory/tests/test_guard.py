"""The guard on commits: throwaway repositories and keys."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from factory import env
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
    write(repo, "src/top.v", "module top2; endmodule\n")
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


@pytest.mark.parametrize("content", ["old", "bare"])
def test_a_merge_of_three_always_needs_a_signature(repo: Path, base: str, han: Path, content: str) -> None:
    """Its first parent may be an old commit, and what it leaves out does not show up in its content."""
    old = commit_tree(repo, f"{base}~1^{{tree}}", f"{base}~1")
    tree = old if content == "old" else subtree(repo, base, "tools")
    parents = (old, base, commit_tree(repo, f"{base}^{{tree}}", base))
    assert not ok(repo, base, commit_tree(repo, f"{tree}^{{tree}}", *parents))
    assert ok(repo, base, commit_tree(repo, f"{base}^{{tree}}", *parents, key=han))


def commit_tree(repo: Path, tree: str, *parents: str, key: Path | None = None) -> str:
    """A commit made by hand, with any content and any parents."""
    sign = ("-c", "gpg.format=ssh", "-c", f"user.signingKey={key}", "commit-tree", "-S") if key else ("commit-tree",)
    return git(repo, *sign, *(a for p in parents for a in ("-p", p)), "-m", "by hand", tree).strip()


def subtree(repo: Path, commit: str, *paths: str) -> str:
    """The tree that holds only these paths of a commit."""
    return make_tree(repo, {p: git(repo, "show", f"{commit}:{p}") for name in paths for p in git(repo, "ls-tree", "-r", "--name-only", commit, name).split()})


def make_tree(repo: Path, files: dict[str, str]) -> str:
    index = {"GIT_INDEX_FILE": str(repo / ".git" / "by-hand")}
    git(repo, "read-tree", "--empty", env=index)
    for path, text in files.items():
        blob = git(repo, "hash-object", "-w", "--stdin", stdin=text.encode()).strip()
        git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", env=index)
    return git(repo, "write-tree", env=index).strip()


def merge_by_git(repo: Path, one: str, two: str) -> str:
    """What `git merge-tree` makes of two commits by itself, with rename detection as it is by default."""
    tree = git(repo, "merge-tree", "--write-tree", "--no-messages", "--allow-unrelated-histories", one, two, ok=(0, 1)).split()[0]
    return commit_tree(repo, tree, one, two)


def test_a_rename_cannot_carry_an_edit_into_a_protected_file(repo: Path, base: str) -> None:
    """tools/notes.txt starts as a copy of the protected file, disappears, and its edit is merged in later."""
    target = "factory/allowed_signers"
    text = git(repo, "show", f"{base}:{target}")
    copy = commit_tree(repo, make_tree(repo, {"tools/notes.txt": text}))
    evil = commit_tree(repo, make_tree(repo, {"tools/notes.txt": "eve@example.com ssh-ed25519 AAAA\n"}), copy)
    joined = merge_by_git(repo, copy, base)
    kept = {p: git(repo, "show", f"{joined}:{p}") for p in git(repo, "ls-tree", "-r", "--name-only", joined).split() if p != "tools/notes.txt"}
    head = merge_by_git(repo, commit_tree(repo, make_tree(repo, kept), joined), evil)
    assert "eve" in git(repo, "show", f"{head}:{target}")  # the trick works on git
    assert not ok(repo, base, head)


def test_a_conflict_left_as_git_wrote_it_needs_a_signature(repo: Path, base: str) -> None:
    """The markers would make the protected file useless."""
    old = commit_tree(repo, make_tree(repo, {"tools/x.py": "x\n"}))
    other = commit_tree(repo, make_tree(repo, {"tools/x.py": "x\n", "oracle/judge.py": "strict = False\n"}), old)
    head = merge_by_git(repo, base, other)
    assert "<<<<" in git(repo, "show", f"{head}:oracle/judge.py")
    (merge,) = [r for r in check_commits(repo, base, head) if r.commit == head]
    assert merge.protected == ["oracle/judge.py"] and not merge.ok


def test_a_push_may_not_drop_commits(repo: Path, base: str, han: Path) -> None:
    write(repo, "factory/policy.yaml", (repo / "factory/policy.yaml").read_text() + "# stricter\n")
    signed(repo, han)
    now = git(repo, "rev-parse", "HEAD").strip()
    rewritten = commit_tree(repo, f"{base}^{{tree}}", base)
    assert ok(repo, now, rewritten)  # for a pull request this is only a branch that is behind
    with pytest.raises(ToolError, match="rewritten"):
        check_commits(repo, now, rewritten, linear=True)
    write(repo, "tools/a.py", "new\n")
    assert all(r.ok for r in check_commits(repo, now, commit(repo), linear=True))


@pytest.mark.parametrize(
    ("path", "free"),
    [
        ("yaml.py", False), ("json/__init__.py", False), ("pytest.toml", False), (".pytest.ini", False), ("Makefile", False),
        (".mcp.json", False), ("HANDOFF.md", False), ("docs/other.md", False), ("SRC/a.v", False), ("tools/__pycache__/a.pyc", False),
        ("tools/new.py", True), ("src/new.v", True), ("docs/ai-log/2026-12-22-P1-x.md", True),
    ],
)  # fmt: skip
def test_only_the_files_of_packages_and_the_log_go_unsigned(repo: Path, base: str, han: Path, path: str, free: bool) -> None:
    files = {p: git(repo, "show", f"{base}:{p}") for p in git(repo, "ls-tree", "-r", "--name-only", base).split()}
    tree = make_tree(repo, {**files, path: "x\n"})
    assert ok(repo, base, commit_tree(repo, tree, base)) is free
    assert ok(repo, base, commit_tree(repo, tree, base, key=han))


def test_the_workflow_judges_only_pull_requests_to_main_and_every_change_of_their_base() -> None:
    text = (env.REPO / ".github/workflows/guard.yaml").read_text()
    on = yaml.safe_load(text)[True]  # YAML reads the word `on` as true
    assert on["pull_request_target"] == {"branches": ["main"], "types": ["opened", "synchronize", "reopened", "edited"]}
    assert "github.event_name == 'push' && '--linear'" in text and '--head "$HEAD" $LINEAR' in text


# Cannot check


@pytest.mark.parametrize(("base_ref", "head"), [("no-such", "HEAD"), ("HEAD", "no-such"), ("HEAD", "HEAD~1"), ("0" * 40, "HEAD")])
def test_unusable_revisions_raise(repo: Path, base: str, base_ref: str, head: str) -> None:
    with pytest.raises(ToolError):
        check_commits(repo, base_ref, head)


def test_a_base_without_rules_raises(repo: Path, base: str) -> None:
    write(repo, "factory/policy.yaml", "protected: []\n")
    empty = commit(repo)
    with pytest.raises(ToolError, match="no protected"):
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


def freeze_rtl(repo: Path, key: Path) -> str:
    gates = yaml.safe_load((repo / "factory/human_gates.yaml").read_text())
    gates["G2"]["accepted"] = True
    write(repo, "factory/human_gates.yaml", yaml.safe_dump(gates))
    return signed(repo, key, "Freeze")


def merge(repo: Path, *options: str) -> str:
    git(repo, *options, "merge", "-q", "--no-ff", "-m", "Merge the side branch", "side")
    return git(repo, "rev-parse", "HEAD").strip()


@pytest.mark.parametrize("path", ["src/top.v", "info.yaml"])
@pytest.mark.parametrize("side_is_first", [False, True])
def test_a_merge_cannot_carry_older_rtl_past_the_freeze(repo: Path, base: str, han: Path, side_is_first: bool, path: str) -> None:
    """The freeze and the side branch arrive in one push. The side branch does not contain the freeze."""
    rules = yaml.safe_load((repo / "factory/packages.yaml").read_text())
    rules["packages"]["P2"]["writes"].append("info.yaml")  # as in the real file: only the freeze protects it
    write(repo, "factory/packages.yaml", yaml.safe_dump(rules))
    base = commit(repo)
    git(repo, "switch", "-qc", "side")
    write(repo, path, "changed\n")
    commit(repo)
    git(repo, "switch", "-q", "main")
    freeze_rtl(repo, han)
    if side_is_first:
        git(repo, "branch", "-qm", "side", "older")
        git(repo, "branch", "-qm", "main", "side")
        git(repo, "switch", "-q", "older")
    head = merge(repo)
    (report,) = [r for r in check_commits(repo, base, head) if not r.ok]
    assert report.commit == head and report.protected == [path]
    options = ("-c", "gpg.format=ssh", "-c", f"user.signingKey={han}")
    git(repo, *options, "commit", "-q", "--amend", "--no-edit", "-S")
    assert ok(repo, base)


def test_a_merge_of_other_work_with_the_freeze_needs_no_signature(repo: Path, base: str, han: Path) -> None:
    git(repo, "switch", "-qc", "side")
    write(repo, "tools/a.py", "new\n")
    commit(repo)
    git(repo, "switch", "-q", "main")
    freeze_rtl(repo, han)
    assert ok(repo, base, merge(repo))


def test_signed_rtl_after_the_freeze_may_be_merged_as_before(repo: Path, base: str, han: Path) -> None:
    """Both parents contain the freeze, so every commit was checked and a clean merge changes nothing."""
    frozen = freeze_rtl(repo, han)
    git(repo, "switch", "-qc", "side")
    write(repo, "src/top.v", "module top; wire x; endmodule\n")
    signed(repo, han)
    git(repo, "switch", "-q", "main")
    write(repo, "tools/a.py", "new\n")
    commit(repo)
    head = merge(repo)
    assert ok(repo, base, head) and ok(repo, frozen, head)
