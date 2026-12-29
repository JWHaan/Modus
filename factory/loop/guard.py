"""Which paths a change may touch: for an agent's edits, and for the commits of a pull request."""
from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path

from factory.env import ToolError, parse_yaml
from factory.loop import freeze
from factory.loop.project import AI_LOG
from factory.loop.workspace import Diff, covers, fold, git, tree_paths
from factory.result import FAIL, PASS, Finding, GateResult

SIGNERS = "factory/allowed_signers"
POLICY = "factory/policy.yaml"
PACKAGES = "factory/packages.yaml"
_SSH_KEYGEN = "/usr/bin/ssh-keygen"


def check_diff(diff: Diff, allowed: list[str], protected: list[str], base_paths: list[str], *, verifier: bool, frozen: bool = False) -> GateResult:
    """Judge an agent's change. A verifier may write protected paths, but only its allowed ones."""
    findings = list(diff.violations)
    spelling: dict[str, str] = {}
    for path in base_paths:
        for prefix in _prefixes(path):
            spelling.setdefault(fold(prefix), prefix)
    for path in diff.paths:
        known = next((spelling[fold(p)] for p in _prefixes(path) if spelling.setdefault(fold(p), p) != p), None)
        is_git = any(part.startswith(".git") for part in fold(path).split("/"))
        if frozen and freeze.locked(path):
            findings.append(Finding("RTL_FROZEN", f"G2 freezes {path}. Only Han can authorize a change.", file=path))
        elif known:
            findings.append(Finding("CASE_COLLISION", f"{path} differs from the existing {known} only by letter case or Unicode form", file=path))
        elif is_git or (covers(protected, path, folded=True) and not (verifier and covers(allowed, path))):
            message = f"{path} is protected: tests, checkers, rules and CI are not yours to change. Undo this edit; if the file is wrong, say so in your final message"
            findings.append(Finding("PROTECTED_PATH", message, file=path))
        elif covers([AI_LOG], path, folded=True):
            findings.append(Finding("PATH_NOT_ALLOWED", f"{path} is in the log that the factory writes itself. Undo this edit", file=path))
        elif not covers(allowed, path):
            message = f"{path} is outside this package. Undo this edit; only {', '.join(allowed)} may change"
            findings.append(Finding("PATH_NOT_ALLOWED", message, file=path))
    if not diff.paths and not findings:
        findings.append(Finding("NO_CHANGE", "no file in the workspace differs from the starting point"))
    metrics = {"added": len(diff.added), "changed": len(diff.changed), "deleted": len(diff.deleted)}
    return GateResult("guard", FAIL if findings else PASS, findings, metrics)


def _prefixes(path: str) -> list[str]:
    parts = path.split("/")
    return ["/".join(parts[:n]) for n in range(1, len(parts) + 1)]


@dataclass
class CommitReport:
    commit: str
    subject: str
    protected: list[str]  # what needs a signature: changed paths, or a merge that cannot be checked
    signed: bool

    @property
    def ok(self) -> bool:
        return self.signed or not self.protected


def check_commits(repo: Path, base: str, head: str, *, linear: bool = False) -> list[CommitReport]:
    """Every commit in base..head that touches a path outside the packages' work must be signed by a key in BASE.

    That work is what a package may write and what is not protected, plus the log of the loop's runs.
    Rules and signers are read from BASE, so a pull request cannot widen its own permissions. With
    `linear`, for a push, HEAD must contain BASE: otherwise the push drops commits, signed ones too.
    """
    base, head = (git(repo, "rev-parse", "--verify", "--end-of-options", f"{r}^{{commit}}").strip() for r in (base, head))
    if linear and base not in git(repo, "merge-base", "--all", base, head, ok=(0, 1)).split():
        raise ToolError("history was rewritten: the new head does not contain the old one, so earlier commits are lost")
    protected, packages = _rule(repo, base, POLICY, "protected"), _rule(repo, base, PACKAGES, "packages")
    unsigned = [f"{AI_LOG}/**", *(pattern for package in packages.values() for pattern in package.get("writes", []))]
    frozen = freeze.GATES in tree_paths(repo, base) and freeze.committed(repo, base)
    frozen_at = set()
    signers = git(repo, "show", f"{base}:{SIGNERS}") if SIGNERS in tree_paths(repo, base) else ""
    commits = git(repo, "rev-list", "--reverse", f"{base}..{head}").split()
    if not commits and base != head:
        raise ToolError("head has no commits that base lacks; are the two revisions the right way round?")
    with tempfile.TemporaryDirectory() as tmp:
        signers_file = Path(tmp) / "allowed_signers"
        signers_file.write_text(signers)
        reports = []
        for commit in commits:
            parents = git(repo, "show", "-s", "--format=%P", commit).split()
            locked = frozen or any(parent in frozen_at for parent in parents)
            if len(parents) > 2:
                touched = [f"a merge of {len(parents)} commits at once, which git cannot redo for comparison"]
            else:
                changed = _changed(repo, commit, parents)
                after = [p for p in parents if p in frozen_at]
                if not frozen and len(after) == 1 and len(parents) == 2:
                    # The other side is older than the freeze, so its commits were not checked for it.
                    names = git(repo, "diff-tree", "-r", "-z", "--no-renames", "--name-only", *after, commit)
                    changed |= {p for p in names.split("\0") if p and freeze.locked(p)}
                if freeze.GATES in changed and freeze.GATES in tree_paths(repo, commit):
                    locked = locked or freeze.committed(repo, commit)
                touched = sorted(p for p in changed if (locked and freeze.locked(p))
                                 or covers(protected, p, folded=True) or not covers(unsigned, p))
            if locked:
                frozen_at.add(commit)
            signed = bool(touched) and has_signers(signers) and _is_signed(repo, commit, signers_file)
            subject = git(repo, "show", "-s", "--format=%s", commit).strip()
            reports.append(CommitReport(commit, subject, touched, signed))
    return reports


def _rule(repo: Path, commit: str, path: str, key: str):
    """One top-level entry of a rules file in a commit. An absent or empty one is an error."""
    rules = parse_yaml(git(repo, "show", f"{commit}:{path}"))
    if not isinstance(rules, dict) or not rules.get(key):
        raise ToolError(f"{path} in the base commit lists no {key}")
    return rules[key]


def has_signers(text: str) -> bool:
    return any(line.strip() and not line.lstrip().startswith("#") for line in text.splitlines())


def _changed(repo: Path, commit: str, parents: list[str]) -> set[str]:
    """Paths a commit changes. For a merge of two: conflicts, and what differs from the merge git makes by itself.

    Git makes that merge without looking for renames, which would carry an edit of one file into another.
    """
    conflicts: list[str] = []
    if len(parents) == 2:
        plain = ("-c", "merge.renames=false", "-c", "merge.directoryRenames=false")
        options = ("--write-tree", "--no-messages", "--name-only", "-z", "--allow-unrelated-histories")
        before, *conflicts = git(repo, *plain, "merge-tree", *options, *parents, ok=(0, 1)).split("\0")
    else:
        before = parents[0] if parents else git(repo, "hash-object", "-t", "tree", "--stdin", stdin=b"").strip()
    names = git(repo, "diff-tree", "-r", "-z", "--no-renames", "--name-only", before, f"{commit}^{{tree}}")
    return {*names.split("\0"), *conflicts} - {""}


def _is_signed(repo: Path, commit: str, signers: Path) -> bool:
    """SSH signatures only: programs for the other formats are replaced by one that always fails."""
    if not Path(_SSH_KEYGEN).exists():
        raise ToolError(f"{_SSH_KEYGEN} is missing, so signatures cannot be checked")
    fixed = {
        "gpg.ssh.allowedSignersFile": signers,
        "gpg.ssh.program": _SSH_KEYGEN,
        "gpg.minTrustLevel": "fully",
        "gpg.program": "/usr/bin/false",
        "gpg.openpgp.program": "/usr/bin/false",
        "gpg.x509.program": "/usr/bin/false",
    }
    options = [part for key, value in fixed.items() for part in ("-c", f"{key}={value}")]
    try:
        git(repo, *options, "verify-commit", commit, env={"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"})
    except ToolError:
        return False
    return True
