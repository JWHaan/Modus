"""acceptance: run the package's trusted tests against the candidate.

The tests come from the trusted repository, never from the candidate tree. They run confined, with
the candidate root as working directory, and call candidate tools through `factory.testing.run_tool`.
The one exception is a verifier package, whose work product is the tests: those come from the
candidate, and the loop then holds the result for Han.
"""
from __future__ import annotations

import hashlib

from factory import env
from factory.gates import strict_pytest
from factory.gates.common import Context, GateError, Report, gate, read_junit, workdir
from factory.result import Finding

TIMEOUT_S = 1800


@gate
def run(ctx: Context, report: Report) -> list[Finding]:
    tests = (ctx.package or {}).get("tests")
    if not tests:
        raise GateError("NO_TESTS", "the package names no acceptance tests")
    source = ctx.root if ctx.package.get("role") == "verifier" else env.REPO
    missing = [t for t in tests if not (source / t).exists()]
    if missing:
        raise GateError("TESTS_MISSING", f"acceptance tests do not exist yet: {', '.join(missing)}")

    work = workdir(ctx, "acceptance")
    config, junit = work / "pytest.ini", work / "junit.xml"
    config.write_text("[pytest]\naddopts =\n")
    proc = env.run(
        [
            # -P keeps the working directory, which is the candidate, off the import path.
            env.PYTHON, "-P", "-m", "pytest", "-c", config, f"--rootdir={source}", "--import-mode=importlib",
            "-p", "no:cacheprovider", "-p", "factory.gates.strict_pytest", "-q", "-ra",
            f"--basetemp={work / 'tmp'}", f"--junitxml={junit}", *(source / t for t in tests),
        ],
        cwd=ctx.root, timeout=TIMEOUT_S, writable=[work],
        env=env.clean_env(
            PYTHONPATH=str(env.REPO), MODUS_ROOT=str(ctx.root), PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"
        ),
    )  # fmt: skip
    (work / "pytest.log").write_text(proc.output)
    report.artifacts.append(str(work / "pytest.log"))
    if proc.timed_out:
        raise GateError("TESTS_TIMEOUT", f"acceptance tests did not finish in {TIMEOUT_S} s")

    seal = [line for line in proc.output.splitlines() if line.startswith(strict_pytest.SEAL)]
    results = read_junit(junit)
    if results is None or not seal or seal[-1].split()[1] != hashlib.sha256(junit.read_bytes()).hexdigest():
        raise GateError("TESTS_NO_REPORT", f"pytest left no trustworthy report: {proc.output[-600:]}")
    report.metrics.update(tests=results.tests, failed=len(results.failed), skipped=len(results.skipped))
    findings = [Finding("ACCEPTANCE_FAILED", text) for text in results.failed]
    findings += [Finding("ACCEPTANCE_SKIPPED", f"a skipped test proves nothing: {text}") for text in results.skipped]
    if findings:
        return findings
    if results.tests == 0:
        raise GateError("NO_TESTS", "pytest collected no tests")
    if proc.returncode != 0:
        raise GateError("TESTS_CRASH", f"pytest exited with {proc.returncode}: {proc.output[-600:]}")
    return []
