# The factory

The factory lets an AI agent write a part of the chip, and accepts the result only if checks that the
agent cannot change all pass. You decide what gets in. [CONTRACTS.md](CONTRACTS.md) has the exact rules.

## How it works

```text
  packages.yaml: what to build, and which files the agent may touch
        |
        v
  1. A private copy of main, without the hidden files
  2. An agent works there: no network, no write access anywhere else  <------+
  3. Guard: did it touch only its own files?                                 |
  4. Gates: lint, simulation, proofs, tests, planted bugs ...                | what went
  5. Regression: do the tests of earlier packages still pass?                | wrong
  6. A second AI session reads the change and looks for tricks               |
        |                                                                    |
        +---- any "no" ------------------------------------------------------+
        |     (it stops after the limits in policy.yaml and writes ESCALATION.md)
        v
  7. A local branch factory/<package>-<run>. You read it, you merge it.
```

Two roles, always in separate runs. The **verifier** writes a package's tests from the specification,
without seeing the implementation. They must fail while it is absent, and every scenario is tried on a chip
that does nothing. The **builder** then has to pass them and cannot change them.

A run never merges, never pushes by itself, and never changes the files you are working on.

## First-time setup

1. Install Rust from <https://rustup.rs> and [Claude Code](https://code.claude.com). Log in to Claude once.
   On Linux also run `sudo apt-get install bubblewrap`: it confines the code that agents write.
2. Run these in the repository:

   ```bash
   scripts/setup.sh
   ./modus doctor
   ```

   Every line of `doctor` should say `ok`. A `FAIL` line says what is missing.
3. Make your signing key, as described below.
4. Commit the factory itself, signed. The `guard` check on GitHub is red for this first push, because it
   judges a push by the rules in the commit before it, and that commit has none yet.

## Your signing key

The tests, the gates and the rules are *protected files* (listed in `policy.yaml`). A commit that
changes one counts only if you signed it. The signature proves that you, not an agent, made the commit.
The same goes for every file that no package in `packages.yaml` may write, such as `HANDOFF.md` or a new file
in the main folder.

**Make the key.** Choose a long passphrase when asked. Do not leave it empty.

```bash
ssh-keygen -t ed25519 -C "signing key for Modus" -f ~/.ssh/modus_signing
```

**Tell the factory about it.** This adds your public key to the list. The public half is not secret.

```bash
echo "$(git config user.email) $(cat ~/.ssh/modus_signing.pub)" >> factory/allowed_signers
```

**Tell git to use it, in this repository only.**

```bash
git config gpg.format ssh
git config user.signingkey ~/.ssh/modus_signing
```

**Sign a commit.** The `-S` makes the signature; git asks for your passphrase. Then check it:

```bash
git commit -S -m "Accept G1"
./modus guard --base HEAD~1 --head HEAD
```

**Why agents cannot use it.** The factory's agents run in a sandbox that cannot read `~/.ssh`, and they
never learn the passphrase. That protection is only as good as your habits:

- Type the passphrase yourself, in your own terminal. Never give it to an assistant or put it in a file.
- Do not add this key to `ssh-agent` or the macOS keychain. Any program you run could then sign as you.
- Read what you sign. The signature says "I checked this".

## Daily use

```bash
./modus status                          # what waits for Han, then what is ready, blocked or landed
./modus run W1 --dry-run                # look at the prompt first; free
./modus run W1                          # start the agent; costs money or plan usage
```

For most packages the tests come first:

```bash
./modus run W3 --role verifier          # an agent writes the tests
./modus run W3                          # an agent builds, once the tests are on main
```

You can run several packages at once, each in its own terminal.

**What waits for you** is the first section of `./modus status`:

- `W16 is working: do not commit on main now` while a run's process lives. `run.json` stores its `pid`. A run
  whose process is gone shows `stopped, not finished`. A run without a `pid` counts as working.
- Each branch `factory/*` that `main` does not contain, with its age and the command that finishes it:
  `git merge --no-ff -S` for a builder, the signing command for a verifier. If the branch changed after its
  review, or no record says that its commit was accepted, the line says so and gives no such command.
- How many commits `main` has that `origin/main` does not have. This reads local refs only, so it is as
  current as your last `git fetch`.
- The days left until the next open gate, or how many days it is overdue.

**Free disk space** with `./modus clean`:

```bash
./modus clean                           # list what would go, with sizes; deletes nothing
./modus clean --yes                     # delete it
```

It touches only runs that ended `accepted` or `needs_human` and whose `Factory-Run:` trailer is on `main`.
It deletes `kit/` (its links to the real tools are removed, not followed), `attempt-N/root` and `attempt-N/tmp`
(a resumed review has `resume-*` in place of `attempt-N`, and the same rules hold),
in a run's `tmp/` only the entries named `gate*`, `cargo` and `target`, and in `attempt-N/out/` the `.vcd` and `.fst`
files over 1 MB, the simulator builds (`build`, `sim_build`, `obj_dir`) and the pytest scratch folders (`tmp`, `.pytest_cache`).
It keeps `ws/`, every `*.log` file, and the records: `run.json`, `prompt.md`, `commit-message.txt`, `ESCALATION.md`,
and per attempt `packet.json`, `session.json`, `review.json`, `review-session.json`, `candidate/`, `candidate.diff`,
`results.json` and `results.xml`. A record inside a folder that goes stays too. It never touches a run that is still
running, blocked or rejected. It refuses to run if `.factory/runs` is a link.

**When a run ends** it prints one of these words:

| Word | Meaning | What you do |
|---|---|---|
| `accepted` | All gates and the reviewer said yes | Read it with `git show BRANCH`, then merge |
| `needs_human` | Tests or proofs that wait for you | Read every line, sign it, then merge |
| `rejected` | The agent did not manage it | Read `ESCALATION.md` in the run's folder |
| `blocked` | Something was missing, a check could not run, or the tests need work | Read the reason; it is not a verdict on the work |

"The tests need work" means that everything else passed, but some planted bugs went unnoticed. Run the
verifier again (`./modus run W7 --role verifier`) for stronger scenarios. If a place that `ESCALATION.md` names
is logic that nothing asks for, the design is at fault instead: run the builder again. `reached: false` in the
report means that no scenario gives the bit the value that would matter. "The proofs need work" means that a planted bug
is not caught or quotes text that the design does not have, or that a proof has no assertion or takes longer than 30
minutes with its cover task and bugs. Correct `formal/` and sign it.
The rejected design is in the run's folder, under `attempt-N/candidate/`.

**To sign a verifier's branch:**

```bash
git switch BRANCH
git commit --amend --no-edit -S
git switch main
```

**To merge**, push the branch and open a pull request (`./modus run W1 --push` does both), wait until all
checks are green, and use **Create a merge commit**. Do not use squash or rebase: both make new commits,
and your signature does not carry over. Never force-push `main`: the guard then fails, because commits are lost.
If the merge has a conflict, resolve it in a signed commit.

**To land a branch of many commits**, such as one that joins tests, factory changes and a program:

- The guard judges each commit. A signature on the last commit or on the merge does not cover the ones before.
- A commit with a line `Factory-Package: W22` stays a commit of its own. Squashed together with other files it no
  longer counts: `./modus status` then shows the package as not landed, and `./modus gate --design` leaves out its tests
  and scenarios and does not fail.

Read every commit (`git log -p main..BRANCH`). Then sign them all. This keeps the merges, the files and the messages; only the commit
numbers change:

```bash
git switch BRANCH
git filter-branch --commit-filter 'git commit-tree -S "$@"' main..BRANCH
git diff refs/original/refs/heads/BRANCH BRANCH    # must print nothing
./modus guard --base main --head BRANCH            # must end with 0 rejected
```

To replace an old mail address in the same step, if all these commits are yours, add this before `--commit-filter`:
`--env-filter 'export GIT_AUTHOR_EMAIL="$(git config user.email)" GIT_COMMITTER_EMAIL="$(git config user.email)"'`.
Git keeps the old commits under `refs/original/`: do not push that. Then merge as above, and check in `./modus status` that each package of the branch is `landed`.

**After you change `spec/isa.yaml` yourself**, run `./modus gen` and commit the tables that it writes. Later
packages are blocked until these are up to date. A run of W1 brings them along.

**To take a package back**, use `git revert` on its commit. `./modus status` then no longer counts it as landed.
This works only if git makes the revert by itself. If you had to resolve a conflict, or changed something else in
the same commit, the package still counts as landed. GitHub's own Revert button with a squash merge hides the
commit number, so the factory cannot see it.

Each accepted run leaves a short report in `docs/ai-log/`, which the competition asks for.

## How to accept a gate

G1 to G4 are decisions that only you can make. Packages that need one wait for it.

1. Read the work that the gate is about. For G1 that is `spec/` and `docs/decisions/`.
2. In `factory/human_gates.yaml`, set `accepted: true` and `date: 2026-12-27` (the real date) on its line.
3. `git commit -S -m "Accept G1" factory/human_gates.yaml`
4. `./modus status` now shows it as accepted.

## All commands

`./modus COMMAND --help` lists the options. Exit code 0 means passed, 1 rejected, 2 could not check.
Four commands can start a paid session: `run` without `--dry-run`, `resume`, `improve` with `--dispatch` or `--allow`,
and `integrate --review`.

| Command | What it does |
|---|---|
| `./modus doctor` | Checks tools, versions, login and signing key |
| `./modus ci-tests` | Runs the factory's tests as the GitHub job `factory` does, in four parts, in a clean clone of HEAD. Refuses with uncommitted work. It finds files that were not committed and import names that clash, such as `from test.x import` in `oracle/tests`. It shares this computer's packages and system, so it cannot find a missing package or code that works only on macOS |
| `./modus status` | Shows what waits for you, every package with its last run, the gates G1 to G4 and the days left |
| `./modus goals` | Checks your five deliverables against evidence. `info.yaml`, `README.md` and `docs/info.md` must no longer describe the template |
| `./modus run W1` | Lets an agent work on a package until it is accepted or a limit is reached |
| `./modus gate hygiene lint` | Runs gates by name on the current files |
| `./modus gate --design` | Runs every gate of the packages that have landed, except mutation; names the scenarios that wait for a later package, and fails on RTL that no landed package accounts for. `--only NAME` runs one of them, `--without NAME` all but one: on GitHub the proofs are a job of their own. `--only mutation` is refused: use `./modus mutate` |
| `./modus gen` | Writes the instruction tables from `spec/isa.yaml`; `--check` only compares |
| `./modus calibrate` | Feeds the gates designs with known bugs and proves that each one is caught |
| `./modus mutate --design` | Plants small bugs in the chip and requires the scenarios to notice. `--jobs N` limits the simulations at the same time. `--part 1/3` judges a third of the scenarios and gives no verdict; `--parts DIR` gives it from the files of all parts |
| `./modus guard --base main --head BRANCH` | Lists changes outside the packages' own files that are not signed |
| `./modus gds-check FILE` | Judges the `metrics.csv` of a chip build |
| `./modus packet RUN` | Shows why the last attempt of a run was rejected |

In the workflow `gates`, every job except the proofs may take 180 minutes; the proofs 240. The weekly mutation run is three jobs with a third of the scenarios each, and a job `mutation` that waits for all others and gives the verdict. If a part failed or is missing, that job fails. The proofs run once a week, and again when a file changes in `src/`, `formal/`, `factory/`, `scripts/` or `.github/`, or `info.yaml` or `modus`. Three files in `factory/` and two of its folders do not count: `human_gates.yaml`, `README.md`, `CONTRACTS.md`, `prompts/` and `tests/`. No verdict of a proof depends on them. A new file in `factory/` counts unless it lies in one of those folders.

## What it costs

The limits are in `policy.yaml` under `loop`. As shipped: at most $5 for one agent session, $25 for one run,
8 attempts, and one hour per session. Three identical failures in a row also stop the run. With a Claude
subscription, a run uses your plan's allowance, and the dollar amounts are what Claude Code reports as the
equivalent. If your plan's usage limit is reached, the run waits up to 6 hours for it to reset and then goes
on with the same attempt; keep the computer awake. A session can end slightly above its limit, and several runs at once each have their own.

## What it does not protect against

- **A direct push to `main`.** The repository is private on a free plan, which has no branch protection.
  A red check on GitHub warns you; it does not stop anybody. Look before you merge.
- **A mistake by the reviewer.** It is an AI model too. It can miss a trick or a bug. It can only say no to
  something that passed the gates, never yes to something that failed.
- **Weak tests.** The gates are as good as the tests and proofs behind them. You are the one who accepts
  those, so that is where your reading time counts most.
- **Bugs that only show late.** For a package, the mutation gate calls a planted bug harmless when it finds no difference
  within a fixed number of clock cycles (40). That is bounded, not proved for all time. The report lists these
  bugs; one in the high bits of a long counter is an example. Those it calls `proven_equal` are proved. For the
  finished chip, `./modus mutate` accepts only a proof, so there such a bug counts as one that the scenarios missed.
- **Bugs that depend on luck at power-up.** Registers start unknown, at 0, at 1 and at a few random values. The
  random ones differ in every run, so a `sim` gate that passed once can fail later. That is a real bug: repeat it
  with the seed from the message, `./modus gate sim --seed N`.
- **Size and timing surprises.** The `budget` gate counts cells before layout, which is an estimate. Only the
  chip build on GitHub, judged by `gds-check`, has the real numbers.
- **Two good changes that clash.** Regression runs the earlier tests on the state of `main` when the run began.
  If `main` has moved since, only the checks on GitHub after the merge see the combination.
- **A commit that claims to be a package.** A package has landed when a commit says so (`Factory-Package: W2`)
  and changes only files of that package. Whether the loop really made that commit cannot be seen, so a small
  edit to W2's files with this line would count as W2. The gates on GitHub then run on it, except the review and
  `mutation`. Look for the matching report in `docs/ai-log/` before you merge.
- **Your own computer.** The sandbox confines the factory's agents. It does not confine other assistants that
  you start yourself in this folder.

## Freeze and release reports

Use `./modus dashboard` for local status. It reads main, local branch tips and the last saved
run of each package. A run whose process is gone shows `stopped, incomplete`. A waiting
reason describes the last recorded phase. A branch awaiting integration still needs combined checks
and human review. Once the signed tests of a verifier run are on main, the package
shows its own state again. The JSON report includes the base, branch, run ID and eligibility separately.

After G2, builders cannot write under `src/` or change `info.yaml`. This includes configuration
and generated includes. The commit guard requires a trusted signature on changes to these paths.
Read-only checks are still available. The dashboard verifies the G2 signature against the previous
signer list and reports committed drift from the original inventory. A changed layout workflow or
power plugin also invalidates matching build evidence.

- `./modus health` checks GitHub Actions for matching layout inputs and HEAD workflows. A quota
  diagnosis requires a matching annotation. Missing or inaccessible evidence stays open.
- `./modus readiness` also runs the five strict goals, including every scenario. It lists open
  human gates, differences between HEAD and main, pending protected changes and freeze issues.
  A clean report does not sign, merge, publish or submit anything.

All three reports support `--json`. Health and readiness exit with 1 for unmet checks.
A command error returns 2. Dashboard is informational. Neither dashboard nor health starts an agent.

## Resuming an interrupted review

`./modus resume RUN_ID` can start a paid independent review using only the original remaining
allowance. It works after the gates passed and before the reviewer started, or while waiting
for reviewer quota. It refuses a running owner, an ambiguous interruption during a billed call,
old records without a checkpoint, a changed base, a changed workspace or a different tool fingerprint.
It rebuilds the review tree from the saved workspace and checks its identity against the gated tree.
A rejected review never creates a branch. If the commit fails after an approved review, the run ends
as `blocked` with the reason, and that review cannot be used again. Generation interruptions still require a new run.

## Combining two program branches

`./modus integrate PACKAGE_A PACKAGE_B --preflight` checks the local acceptance records, builds an isolated
combined tree and compares every assembled image and certificate. Omit `--preflight` to run
the union of both packages' local gates, including simulation of both sets of scenarios and
regression of earlier acceptance tests. Each rehearsal writes its inputs and results under
`.factory/integration/<tree>/`. It rechecks main and the candidate tips before reporting success.

Both packages must show `awaiting integration` in `./modus status`: two accepted local builder
records on current main with matching branch trailers. `run.json` stores the commit that was accepted,
and a branch that holds another one is refused. A record from before this was stored shows
`accepted, but its run names no commit` and is refused too: run that package again. The exact hashes
are in `inputs.json`. Rehearsals never merge or substitute for review.

Add `--review` to request a separately budgeted independent reviewer after a successful full
integration rehearsal. A preflight cannot invoke the reviewer. The combined diff, original
package requirements and gate metrics go to one fresh session. Review failure blocks the
command. The human landing decision remains separate.

## Local iteration

Run `./modus verify programs` to rebuild the images. The default mode, `shadow`, reruns
the gate and compares coverage with the last local pass. Use `--mode refresh` to run from
scratch and `--mode reuse` to read an identical successful result. The command prints whether
it ran the check. The duration on a hit belongs to the original run. Only this command reads
`.factory/local-verify`. Delete that directory to discard all local reuse. Keep this local
store private and trusted.

The key includes working file contents and modes, the selected gate and package scope,
seed, policy, tool fingerprints and execution environment. Only the program rebuild can reuse
a result across revisions when just README.md and docs/ change. Other keys include HEAD.
Changes outside the measured files,
including system libraries, may require a refresh. Unsupported gates always use their normal
commands. Simulation requires a fixed seed, as in `./modus verify sim --seed 17`. This uses
one random start alongside zero and one initialization. Release simulation keeps the full
start policy and always runs independently.

## Evidence and experiments

| Command | Output |
|---|---|
| `./modus evidence` | Rebuilds every program, checks the write-up and records artifact hashes and formal task declarations in `.factory/evidence/index.json` |
| `./modus capabilities` | Program memory, thread IDs, driven pins and minimum event slack. If a program uses data memory and its words are not known here, it says so |
| `./modus capabilities uart onewire --json` | Static pair check with linked scenario names and declared data allocations |
| `./modus campaign calibration` | One good design and one planted one-cycle fault |
| `./modus campaign concurrency --seed 17` | Icarus control and concurrent 1-Wire waveform comparison |
| `./modus campaign isolation` | UART beside stalled SPI and I2C |
| `./modus campaign host` | All threads, waits and loading beside a running thread |
| `./modus campaign nec` | The long-read regression of W19 |
| `./modus campaign timing` | Deadline boundaries and refusals |
| `./modus campaign random` | Existing fixed-seed model and reference comparisons |
| `./modus campaign reset` | Top, core and FIFO acceptance suites |
| `./modus campaign mutation` | The existing mutation gate with a recorded seed |

Campaigns create separate reports under `.factory/campaigns` with the replay command, input
digest, result and available counterexamples. The seed is used by randomized gates. Fixed
test fixtures keep their original stimuli. An interrupted campaign leaves an incomplete report.
A report from another revision may be useful for investigation and cannot clear a release gate.
The evidence index lists declared proof obligations. Use the formal gate for proof outcomes.
Static checks use the unrelocated files and their declared data allocations. Read-only inputs
and board wiring still need review.

## Provider selection and work recommendations

Claude remains the default for both roles. A reviewed change in the protected policy can set
`loop.providers.builder` or `loop.providers.reviewer` to a mapping containing `type: local-json`,
`executable` (absolute path) and `sha256` (digest of the executable). The builder setting also
handles verifier generation. Each invocation starts a new offline process in the existing
sandbox. The executable must run without network access, authentication or a daemon. A changed
executable, unavailable sandbox or malformed response stops the attempt without fallback.

The process receives one JSON object with `role`, `prompt`, `timeout_s` and a zero dollar budget
on stdin. It returns a single JSON object with `status` equal to `done` and a string `summary`.
A builder writes only in its workspace and private scratch directory. A reviewer has read-only
candidate access and returns a `verdict` matching the schema in `loop/review.py`.

`./modus improve --json` records ranked recommendations without starting an agent. The report
uses package eligibility, release gates, recent CI evidence, campaign gaps and prior costs.
Refresh CI with `./modus health`. Decisions stay under `.factory/decisions`.

**Paid execution is opt-in.** After review, `./modus improve --allow PACKAGE_A PACKAGE_B --budget 3`
authorizes at most one eligible package from that list with up to three dollars of reported
usage. `--dispatch PACKAGE_A` selects only that one. Both forms require an explicit budget within policy.
Neither merges nor pushes. Any value of `accepted` for G3 or G4 except `false` or empty stops this dispatch. Resuming preserves the original ceiling.
