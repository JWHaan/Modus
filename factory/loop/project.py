"""The project's rules and the state of its packages, derived from files and git history."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from factory.env import ToolError, load_yaml
from factory.loop import freeze
from factory.loop.checks import REGRESSION, TESTS_RED, TRYOUT
from factory.loop.workspace import covers, git, tree_paths

MAIN = "main"
BUILDER = "builder"
VERIFIER = "verifier"
PACKAGE_TRAILER = "Factory-Package"
TESTS_TRAILER = "Factory-Tests"  # tests for a package are not the package itself
RUN_TRAILER = "Factory-Run"
AI_LOG = "docs/ai-log"  # one file per run, written by the engine after the change is judged
SCENARIOS = "test/scenarios/*.yaml"
ANY_SCENARIO = "test/scenarios/any.yaml"  # to ask whether a package's verifier may write scenarios
_REVERT = re.compile(r"^This reverts commit ([0-9a-f]{40})\b", re.M)


@dataclass(frozen=True)
class Plan:
    """What one run may do. A verifier run on a builder's package writes only that package's tests."""

    role: str
    writes_tests_for_builder: bool
    allowed: list[str]
    hidden: list[str]
    gates: list[str]
    tests: list[str]  # the acceptance tests to pass, or to write
    earlier_tests: list[str]  # those of landed packages, which must still pass
    landed: list[str]  # packages whose scenarios must pass too

    def judged(self, package: dict) -> dict:
        """The package as the checks see it in this run."""
        return {**package, "tests": self.tests, "earlier_tests": self.earlier_tests, "landed": self.landed}


class Project:
    def __init__(self, repo: Path) -> None:
        self.repo = repo
        self._claims: dict[str, tuple] = {}
        self.policy = load_yaml(repo / "factory" / "policy.yaml")
        self.human_gates = load_yaml(repo / "factory" / "human_gates.yaml")
        entries = load_yaml(repo / "factory" / "packages.yaml").get("packages")
        if not isinstance(entries, dict) or not entries:
            raise ToolError("factory/packages.yaml lists no packages")
        self.packages: dict[str, dict] = {name: {**entry, "id": name} for name, entry in entries.items()}

    def package(self, name: str) -> dict:
        if name not in self.packages:
            raise ToolError(f"unknown package {name}; known: {', '.join(self.packages)}")
        return self.packages[name]

    def commit(self, ref: str = MAIN) -> str:
        return git(self.repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").strip()

    def landed(self, commit: str) -> set[str]:
        """Packages built with the factory, or landed by a commit reachable from here."""
        found = {name for name, _, stray in self.claims(commit) if not stray}
        return {n for n, p in self.packages.items() if n in found or p.get("status") == "built_with_factory"}

    def claims(self, commit: str) -> list[tuple[str, str, list[str]]]:
        """Each trailer that names a package: the package, its commit, and why it does not count, if so.

        The files alone do not tell what landed: several packages write to the same folder. The trailer
        alone proves nothing either: anybody can write it, so the commit must hold that package's work
        and nothing else. A reverted commit is left out, but only if the change is really undone.
        """
        # Reuse only resolved, immutable revisions. A branch can move between calls.
        immutable = re.fullmatch(r"[0-9a-f]{40}", commit)
        if immutable and commit in self._claims:
            return [(name, sha, list(stray)) for name, sha, stray in self._claims[commit]]
        if git(self.repo, "rev-parse", "--is-shallow-repository").strip() != "false":
            raise ToolError("this is a shallow clone, so landed packages cannot be seen; fetch the full history")
        log = git(self.repo, "log", "-z", "--topo-order", f"--format=%H%x01%(trailers:key={PACKAGE_TRAILER},valueonly)%x01%B", commit)
        found: list[tuple[str, str, list[str]]] = []
        reverted: set[str] = set()
        for entry in filter(None, log.split("\0")):  # newest first, so a revert that was itself reverted is skipped in time
            sha, trailers, body = entry.split("\x01", 2)
            if sha in reverted:
                continue
            names = {line.strip() for line in trailers.splitlines()} & self.packages.keys()
            found += [(name, sha, self._not_its_work(name, sha)) for name in sorted(names)]
            for target in filter(lambda t: self._undoes(sha, t), _REVERT.findall(body)):
                # For a merge this is everything that it brought in; 128 is a commit that is not here.
                reverted |= {target, *git(self.repo, "rev-list", f"{target}^1..{target}", ok=(0, 128)).split()}
        if immutable:
            self._claims[commit] = tuple((name, sha, tuple(stray)) for name, sha, stray in found)
        return found

    def _not_its_work(self, name: str, commit: str) -> list[str]:
        """What a commit changes, compared with its first parent, that a run of the package may not write."""
        package = self.packages[name]
        allowed = [*package.get("writes", []), *package.get("rebuilds", []), *(package.get("tests", []) if package.get("role") == VERIFIER else [])]
        options = ("--root", "--no-commit-id", "--diff-merges=first-parent", "-r", "-z", "--no-renames", "--name-only")
        changed = [p for p in git(self.repo, "diff-tree", *options, commit).split("\0") if p and not covers([AI_LOG], p)]
        return sorted(p for p in changed if not covers(allowed, p)) if changed else ["no file of the package"]

    def _undoes(self, commit: str, target: str) -> bool:
        """Whether the commit leaves exactly what `git revert` of the target makes without help."""
        parent = f"{commit}^1"
        if git(self.repo, "merge-base", "--all", target, parent, ok=(0, 1, 128)).split() != [target]:
            return False  # not an earlier commit of this history
        reverted = git(self.repo, "merge-tree", "--write-tree", "--no-messages", f"--merge-base={target}", parent, f"{target}^1", ok=(0, 1, 128))
        return reverted.split()[:1] == git(self.repo, "rev-parse", f"{commit}^{{tree}}").split()

    def unlanded_source(self, commit: str) -> list[str]:
        """Files in src/ that differ from the template chip although no landed package may write them."""
        landed = self.landed(commit)
        writes = [w for n, p in self.packages.items() if n in landed for w in p.get("writes", [])]
        names = git(self.repo, "diff-tree", "-r", "-z", "--no-renames", "--name-only", self.policy["toolchain"]["template_src"], f"{commit}:src")
        return [path for path in (f"src/{n}" for n in names.split("\0") if n) if not covers(writes, path)]

    def missing_tests(self, package: dict, commit: str) -> list[str]:
        """Acceptance test paths that hold no committed file. A verifier package writes its own."""
        if package.get("role") == VERIFIER:
            return []
        paths = tree_paths(self.repo, commit)
        return [t for t in package.get("tests", []) if not any(covers([t], p) for p in paths)]

    def lacks_scenarios(self, package: dict, commit: str) -> bool:
        """The sim gate needs a committed scenario, and no builder may write one.

        If the package's verifier writes scenarios, one of those must exist: others say nothing about it.
        """
        if "sim" not in package.get("gates", []):
            return False
        wanted = {package["id"]} if covers(package.get("verifier_writes", []), ANY_SCENARIO) else self.landed(commit) | {package["id"]}
        paths = [p for p in tree_paths(self.repo, commit) if covers([SCENARIOS], p)]
        return not any(self._owner(commit, p) in wanted for p in paths)

    def _owner(self, commit: str, scenario: str) -> str | None:
        try:
            data = yaml.safe_load(git(self.repo, "show", f"{commit}:{scenario}"))
        except yaml.YAMLError as exc:
            raise ToolError(f"{scenario} is not valid YAML: {exc}") from exc
        owner = data.get("package") if isinstance(data, dict) else None
        return owner if isinstance(owner, str) else None

    def blockers(self, package: dict, commit: str) -> list[str]:
        """Unmet needs and human decisions, which stop every role."""
        landed = self.landed(commit)
        reasons = [f"needs {n}" for n in package.get("needs", []) if n not in landed]
        gate = package.get("human_gate")
        if gate and (self.human_gates.get(gate) or {}).get("accepted") is not True:
            reasons.append(f"waits for Han to accept {gate}")
        return reasons

    def plan(self, package: dict, role: str | None, commit: str) -> Plan:
        own_role = package.get("role", BUILDER)
        role = role or own_role
        writes, hides = package.get("writes", []), package.get("hides", [])
        tests, gates = package.get("tests", []), package.get("gates", [])
        if not writes or not gates:
            raise ToolError(f"{package['id']} has no work for an agent")
        if role == own_role:
            if freeze.active(self.human_gates):
                writes = [p for p in writes if not freeze.locked(p)]
                if not writes:
                    raise ToolError(f"{package['id']} frozen by G2. Read-only gates remain available.")
            earlier = self._earlier_tests(package, commit)
            allowed = [*writes, *tests] if role == VERIFIER else writes
            if package.get("rebuilds") and any(covers(["programs/**/*.asm"], p) for p in tree_paths(self.repo, commit)):
                allowed, gates = [*allowed, *package["rebuilds"]], [*gates, "programs"]
            gates = [*gates, *([REGRESSION] if earlier else [])]
            return Plan(role, False, allowed, hides, gates, tests, earlier, sorted(self.landed(commit)))
        if role == BUILDER:
            raise ToolError(f"{package['id']} is verifier work; run it without --role builder")
        own_tests = self.own_tests(package)
        if not own_tests:
            raise ToolError(f"{package['id']} has no acceptance tests to write; its gates judge it directly")
        allowed = [*own_tests, *package.get("verifier_writes", [])]
        checks = [TESTS_RED, *([TRYOUT] if covers(allowed, ANY_SCENARIO) or covers(allowed, "formal/manifest.yaml") else [])]
        return Plan(role, True, allowed, [*hides, *writes], checks, own_tests, [], [])

    def own_tests(self, package: dict) -> list[str]:
        """Without the tests that a needed package brings: those are not this package's to change."""
        needed: set[str] = set()
        queue = list(package.get("needs", []))
        while queue:
            name = queue.pop()
            if name not in needed:
                needed.add(name)
                queue += self.package(name).get("needs", [])
        borrowed = {t for n in needed for t in self.packages[n].get("tests", [])}
        return [t for t in package.get("tests", []) if t not in borrowed]

    def _earlier_tests(self, package: dict, commit: str) -> list[str]:
        """Committed acceptance tests of other landed packages that this package's gates do not run anyway."""
        own = package.get("tests", []) if "acceptance" in package["gates"] else []
        landed = self.landed(commit) - {package["id"]}
        tests = dict.fromkeys(
            t for n, p in self.packages.items() if n in landed and "acceptance" in p.get("gates", []) for t in p.get("tests", [])
        )
        paths = tree_paths(self.repo, commit)
        # Only test/ holds pytest files; formal/ has its own gate.
        return [t for t in tests if t not in own and t.startswith("test/") and any(covers([t], p) for p in paths)]

    def changed_protected(self, commit: str) -> list[str]:
        """Protected paths whose file on disk is not the committed one."""
        diff = git(self.repo, "diff", "--name-only", "-z", "--no-renames", "--no-ext-diff", commit)
        untracked = git(self.repo, "ls-files", "-z", "--others", "--exclude-standard")
        paths = {p for p in (diff + untracked).split("\0") if p}
        return sorted(p for p in paths if covers(self.policy["protected"], p, folded=True))
