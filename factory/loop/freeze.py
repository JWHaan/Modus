"""G2 locks the complete source tree, including generated files and the layout configuration."""
from pathlib import Path

from factory.env import parse_yaml
from factory.loop.workspace import covers, git

GATES = "factory/human_gates.yaml"
LOCKED = ["src", "src/**", "info.yaml"]


def active(gates: dict) -> bool:
    return gates.get("G2", {}).get("accepted") is True


def committed(repo: Path, revision: str) -> bool:
    return active(parse_yaml(git(repo, "show", f"{revision}:{GATES}")))


def locked(path: str) -> bool:
    return covers(LOCKED, path, folded=True)


def inventory(repo: Path, revision: str) -> dict:
    """Find the start of the current uninterrupted freeze on the first-parent history."""
    if not committed(repo, revision):
        return {"active": False}
    anchor = None
    for sha in git(repo, "log", "--first-parent", "--format=%H", revision, "--", GATES).split():
        if not committed(repo, sha):
            break
        anchor = sha
    if not anchor:
        raise ValueError("Cannot establish G2 baseline")
    # Trust the signing keys from before acceptance, as the commit guard does.
    from factory.loop.guard import check_commits

    reports = check_commits(repo, f"{anchor}^1", anchor)
    signed = any(r.commit == anchor and r.signed for r in reports)
    paths = ["src", "info.yaml", "librelane_plugin_modus_power", ".github/workflows/gds.yaml"]
    changed = git(repo, "diff", "--no-renames", "--name-only", "-z", anchor, revision, "--", *paths)
    return {"active": True, "baseline": anchor, "signed": signed,
            "files": git(repo, "ls-tree", "-r", "--name-only", anchor, "--", *paths).splitlines(),
            "drift": list(filter(None, changed.split("\0")))}
