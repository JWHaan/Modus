"""The agent's private copy of the project, and a trustworthy account of what changed in it."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tarfile
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from factory.env import ToolError
from factory.result import Finding

# What tools leave behind. It is never copied out, so it is not judged, not landed, and absent when the
# candidate is judged. Cargo's `target` counts only beside a Cargo.toml.
_CACHES = {"__pycache__", ".pytest_cache", ".DS_Store"}
_MAX_WALK = 50_000
_MAX_PATH = 200
_PLAIN_NAME = re.compile(r"[ -~]+")  # printable ASCII


def git(
    repo: Path, *args: str | Path, env: dict[str, str] | None = None, stdin: bytes | None = None, ok: tuple[int, ...] = (0,)
) -> str:
    """Run git on a trusted repository. Any exit code not in `ok` raises ToolError."""
    full = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    full.update({"GIT_NO_REPLACE_OBJECTS": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C", **(env or {})})
    cmd = ["git", "-c", "core.quotePath=false", "-c", "core.precomposeUnicode=false", *map(str, args)]
    try:
        proc = subprocess.run(cmd, cwd=repo, env=full, input=stdin, capture_output=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ToolError(f"git {args[0]} did not run: {exc}") from exc
    if proc.returncode not in ok:
        raise ToolError(f"git {args[0]} failed: {proc.stderr.decode(errors='replace').strip()[:500]}")
    return proc.stdout.decode("utf-8", "surrogateescape")


def fold(path: str) -> str:
    """Two spellings that macOS treats as one file fold to the same string."""
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", path).casefold())


@lru_cache(maxsize=None)
def glob_regex(pattern: str) -> re.Pattern[str]:
    """`**` crosses directories, `*` and `?` do not."""
    out = ""
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".+", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(out, re.DOTALL)


def covers(patterns: list[str], path: str, *, folded: bool = False) -> bool:
    """Whether a pattern matches the path. A pattern without a wildcard also covers a directory.

    With `folded`, letter case and Unicode form are ignored, and a pattern that matches a parent
    directory, or a file put where a covered directory belongs, counts too.
    """
    names = [path]
    if folded:
        parts = fold(path).split("/")
        names = ["/".join(parts[:n]) for n in range(1, len(parts) + 1)]
    for pattern in patterns:
        if folded:
            pattern = fold(pattern)
        variants = [pattern] if "*" in pattern else [pattern, pattern + "/**"]
        if folded and pattern.endswith("/**"):
            variants.append(pattern[:-3])
        if any(glob_regex(v).fullmatch(n) for v in variants for n in names):
            return True
    return False


def tree_paths(repo: Path, commit: str) -> list[str]:
    return [p for p in git(repo, "ls-tree", "-r", "-z", "--name-only", commit).split("\0") if p]


def export(repo: Path, commit: str, dest: Path) -> None:
    """Write a clean copy of a commit, without any history, into a new directory."""
    dest.mkdir(parents=True)
    tar = dest.parent / f".{dest.name}.tar"
    try:
        git(repo, "archive", "--format=tar", "-o", tar, commit)
        with tarfile.open(tar) as archive:
            archive.extractall(dest, filter="data")
    finally:
        tar.unlink(missing_ok=True)


def remove(root: Path, patterns: list[str]) -> list[str]:
    """Delete the files that match, then the directories this empties. Returns the files."""
    gone = [p for p in _files(root) if covers(patterns, p)]
    for rel in gone:
        _unlink(root, rel)
    return gone


def hidden_from_tools(root: Path, package: dict) -> list[Path]:
    """The package's hidden paths in a tree under judgement, if the package writes programs that run here.

    Those programs could read and print them. RTL and protocol programs cannot, and their tests may
    need the hidden part, such as the model that the RTL is compared with.
    """
    if not any(p.startswith(("tools/", "model/")) for p in package.get("writes", [])):
        return []
    found = [p.removesuffix("/**") for p in package.get("hides", [])]
    if odd := [p for p in found if "*" in p]:
        raise ToolError(f"cannot hide {odd[0]} from a program: only a file or a whole folder")
    return [root / p for p in found]


def _unlink(root: Path, rel: str) -> None:
    (root / rel).unlink()
    for parent in (root / rel).parents:
        if parent == root or any(parent.iterdir()):
            break
        parent.rmdir()


def _files(root: Path) -> list[str]:
    return [str((Path(d) / n).relative_to(root)) for d, _, names in os.walk(root) for n in names]


@dataclass
class Diff:
    """What the agent did. `files` holds the content, copied out of the agent's reach."""

    added: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    violations: list[Finding] = field(default_factory=list)
    snapshot: Path = Path()

    @property
    def paths(self) -> list[str]:
        return sorted(self.added + self.changed + self.deleted)

    @property
    def written(self) -> list[str]:
        return sorted(self.added + self.changed)

    def is_executable(self, path: str) -> bool:
        return bool((self.snapshot / path).stat().st_mode & 0o100)


class Workspace:
    """`root` is the agent's directory. It holds one baseline commit and no other history."""

    def __init__(self, repo: Path, commit: str, root: Path, hidden: list[str]) -> None:
        self.root = root
        export(repo, commit, root)
        self.hidden = remove(root, hidden)
        self._baseline: dict[str, tuple[str, bool]] = {}
        self._largest = 0  # an unchanged file may be over the limit for changed ones
        for rel in _files(root):
            path = root / rel
            if path.is_symlink():
                raise ToolError(f"{rel} is a symlink; the project may not contain symlinks")
            self._baseline[rel] = (_digest(path.read_bytes()), bool(path.stat().st_mode & 0o100))
            self._largest = max(self._largest, path.stat().st_size)
        who = {f"GIT_{r}_{k}": v for r in ("AUTHOR", "COMMITTER") for k, v in (("NAME", "factory"), ("EMAIL", "factory@localhost"))}
        plain = ("-c", "core.hooksPath=/dev/null", "-c", "commit.gpgSign=false", "-c", "init.templateDir=")
        git(root, *plain, "init", "-q", "-b", "main")
        git(root, *plain, "add", "-A", "-f")
        git(root, *plain, "commit", "-q", "--allow-empty", "-m", "Baseline", env=who)

    def collect(self, snapshot: Path, max_files: int, max_bytes: int) -> Diff:
        """Compare the file system with the baseline and copy every written file to `snapshot`.

        The workspace's own git is never asked: the agent controls its index, ignore rules and hooks.
        """
        snapshot.mkdir(parents=True)
        diff = Diff(snapshot=snapshot)
        seen: set[str] = set()
        for rel, reason in self._walk(diff.violations):
            seen.add(rel)
            if reason:
                diff.violations.append(Finding("SPECIAL_FILE", f"{_show(rel)} is {reason}; use ordinary files", file=_show(rel)))
                continue
            try:
                data, executable = _read(self.root / rel, max(max_bytes, self._largest))
            except OSError as exc:
                diff.violations.append(Finding("UNREADABLE_FILE", f"{_show(rel)} cannot be read: {exc.strerror}", file=_show(rel)))
                continue
            if self._baseline.get(rel) == (_digest(data), executable):
                continue
            if len(data) > max_bytes:
                diff.violations.append(Finding("FILE_TOO_LARGE", f"{rel} is over the limit of {max_bytes} bytes", file=rel))
                continue
            (diff.changed if rel in self._baseline else diff.added).append(rel)
            if len(diff.paths) > max_files:
                break
            target = snapshot / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            target.chmod(0o755 if executable else 0o644)
        else:
            diff.deleted = sorted(set(self._baseline) - seen)
        if len(diff.paths) > max_files:
            message = f"{len(diff.paths)} or more files changed; the limit is {max_files}. Remove scratch output"
            diff.violations.append(Finding("TOO_MANY_FILES", message))
        return diff

    def _walk(self, violations: list[Finding]):
        """Yield (path, reason it is not acceptable or None) for everything except top-level .git."""
        stack = [""]
        count = 0
        while stack:
            folder = stack.pop()
            try:
                entries = sorted(os.scandir(self.root / folder), key=lambda e: e.name)
            except OSError as exc:
                violations.append(Finding("UNREADABLE_FILE", f"directory {_show(folder) or '.'} cannot be read: {exc.strerror}"))
                continue
            is_crate = any(e.name == "Cargo.toml" for e in entries)
            for entry in entries:
                rel = f"{folder}/{entry.name}" if folder else entry.name
                leftover = entry.name in _CACHES or (entry.name == "target" and is_crate)
                if rel == ".git" or (leftover and not self._in_baseline(rel)):
                    continue
                count += 1
                if count > _MAX_WALK:
                    violations.append(Finding("TOO_MANY_FILES", f"the workspace has more than {_MAX_WALK} entries"))
                    return
                if len(rel) > _MAX_PATH:
                    yield rel, f"a path of more than {_MAX_PATH} characters"
                    continue
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError as exc:
                    yield rel, f"not readable ({exc.strerror})"
                    continue
                if stat.S_ISDIR(info.st_mode):
                    stack.append(rel)
                elif stat.S_ISLNK(info.st_mode):
                    yield rel, "a symlink"
                elif not stat.S_ISREG(info.st_mode):
                    yield rel, "a special file"
                elif info.st_nlink > 1:
                    yield rel, "a hard link"
                elif rel not in self._baseline and (not _PLAIN_NAME.fullmatch(rel) or set(rel) & set("\\:~")):
                    # Git refuses some of these names, and others mean different files on other systems.
                    yield rel, "named with something else than plain ASCII, or with a backslash, colon or tilde"
                else:
                    yield rel, None

    def _in_baseline(self, rel: str) -> bool:
        return any(p == rel or p.startswith(rel + "/") for p in self._baseline)


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _show(path: str) -> str:
    """A path that is safe to print and to put in JSON."""
    return json.dumps(path)[1:-1] if not path.isprintable() else path


def _read(path: Path, limit: int) -> tuple[bytes, bool]:
    """Read at most one byte over the limit, refusing links swapped in after the walk."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise OSError(0, "it is not a regular file")
        return handle.read(limit + 1), bool(info.st_mode & 0o100)


def overlay(root: Path, diff: Diff) -> None:
    """Apply the collected change to a clean export."""
    for rel in diff.deleted:
        _unlink(root, rel)
    for rel in diff.written:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(diff.snapshot / rel, target)
        shutil.copymode(diff.snapshot / rel, target)


def write_tree(repo: Path, commit: str, diff: Diff, index: Path, extra: dict[str, bytes] | None = None) -> str:
    """Store base plus change as a git tree through a private index. No checkout is touched."""
    env = {"GIT_INDEX_FILE": str(index)}
    index.unlink(missing_ok=True)
    git(repo, "read-tree", commit, env=env)
    for rel in diff.deleted:
        git(repo, "update-index", "--force-remove", "--", rel, env=env)
    contents = {rel: ((diff.snapshot / rel).read_bytes(), diff.is_executable(rel)) for rel in diff.written}
    contents.update({rel: (data, False) for rel, data in (extra or {}).items()})
    for rel, (data, executable) in contents.items():
        oid = git(repo, "hash-object", "-w", "--no-filters", "--stdin", stdin=data).strip()
        mode = "100755" if executable else "100644"
        git(repo, "update-index", "--add", "--replace", "--cacheinfo", f"{mode},{oid},{rel}", env=env)
    tree = git(repo, "write-tree", env=env).strip()
    index.unlink(missing_ok=True)
    return tree
