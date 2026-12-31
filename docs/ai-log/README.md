# AI log: every finished run of the factory

An AI agent writes, automatic gates and a second AI session judge, and a person signs what is protected. This page lists all
27 runs that had finished when it was made, from 2026-12-23 to 2026-12-29, also those that failed. The other files in this folder are
the reports of single runs. Work that no run did is [below](#work-outside-the-factory-runs). Three refusals are told in full in [refusals.md](../writeup/refusals.md).

- **Results:** 12 accepted, 7 passed and handed to a person, 8 blocked.
- **Refused attempts:** 27: 25 by the reviewer, 2 by the `budget` gate.
- **Usage:** $184.94 booked, of which $5.00 is an allowance and not a measurement (a).

| Started (UTC) | Run | Package | Role | Attempts | Attempts refused | Usage, $ | Result | Commit |
|---|---|---|---|---|---|---|---|---|
| 2026-12-23 | `20261223-025714-46c2` | W1 | builder | 5 | 2 by the reviewer | 7.48 | **Blocked**: the same failure three times in a row: the plan's 5-hour usage limit | - |
| 2026-12-23 | [`20261223-054242-17b3`](2026-12-23-W1-20261223-054242-17b3.md) | W1 | builder | 3 | 2 by the reviewer | 9.46 | Accepted by gates and reviewer | `2120ce9` |
| 2026-12-23 | [`20261223-061433-e94a`](2026-12-23-W2-20261223-061433-e94a.md) | W2 | verifier | 6 | 5 by the reviewer | 25.22 | **Blocked**: the run's budget of $25 was spent | `67723c1` |
| 2026-12-23 | [`20261223-061436-88ab`](2026-12-23-W3-20261223-061436-88ab.md) | W3 | verifier | 2 | 1 by the reviewer | 4.67 | Passed; then waited for a human's review and signed commit | `0f9c7cb` |
| 2026-12-23 | [`20261223-064252-2b40`](2026-12-23-W3-20261223-064252-2b40.md) | W3 | builder | 1 | none | 2.68 | Accepted by gates and reviewer | `cef1008` |
| 2026-12-23 | [`20261223-125608-bf43`](2026-12-23-W2-20261223-125608-bf43.md) | W2 | builder | 1 | none | 2.88 | Accepted by gates and reviewer | `7a15f2f` |
| 2026-12-23 | [`20261223-131726-0f0c`](2026-12-23-W5-20261223-131726-0f0c.md) | W5 | verifier | 3 | 2 by the reviewer | 16.60 | Passed; then waited for a human's review and signed commit | `2557fd4` |
| 2026-12-23 | [`20261223-164132-1773`](2026-12-23-W4-20261223-164132-1773.md) | W4 | verifier | 1 | none | 5.35 | Passed; then waited for a human's review and signed commit | `7b0d70c` |
| 2026-12-23 | `20261223-164132-ec9d` | W5 | builder | 3 | 2 by `budget` | 4.10 (b) | **Blocked**: stopped by hand: its `budget` gate could not pass before W6 and W7 existed | - |
| 2026-12-23 | [`20261223-175921-bbca`](2026-12-23-W5-20261223-175921-bbca.md) | W5 | builder | 2 | 1 by the reviewer | 3.97 | Accepted by gates and reviewer | `0b0cdba` |
| 2026-12-23 | [`20261223-175921-be16`](2026-12-23-W4-20261223-175921-be16.md) | W4 | builder | 1 | none | 3.45 | Accepted by gates and reviewer | `a966812` |
| 2026-12-24 | [`20261224-003714-d928`](2026-12-24-W6-20261224-003714-d928.md) | W6 | verifier | 3 | 2 by the reviewer | 12.81 | Passed; then waited for a human's review and signed commit | `5b82a40` |
| 2026-12-24 | [`20261224-055512-6353`](2026-12-24-W6-20261224-055512-6353.md) | W6 | builder | 1 | none | 2.58 | Accepted by gates and reviewer | `c271ff9` |
| 2026-12-24 | `20261224-151539-0fd2` | W7 | verifier | 1 | none | 1.56 | **Blocked**: the plan's weekly usage limit | - |
| 2026-12-24 | `20261224-151542-bb28` | W10 | verifier | 1 | none | 1.91 | **Blocked**: the plan's weekly usage limit | - |
| 2026-12-25 | `20261225-004926-76de` | W7 | verifier | 1 | none | 0.00 (b) | **Blocked**: interrupted | - |
| 2026-12-25 | `20261225-004928-6d2f` | W10 | verifier | 1 | none | 0.00 (b) | **Blocked**: interrupted | - |
| 2026-12-25 | [`20261225-004944-b68a`](2026-12-25-W7-20261225-004944-b68a.md) | W7 | verifier | 3 | 2 by the reviewer | 15.76 | Passed; then waited for a human's review and signed commit | `3ae0fe1` |
| 2026-12-25 | [`20261225-004948-d9f1`](2026-12-25-W10-20261225-004948-d9f1.md) | W10 | verifier | 2 | 1 by the reviewer | 9.19 | Passed; then waited for a human's review and signed commit | `4f578c1` |
| 2026-12-25 | [`20261225-095959-664b`](2026-12-25-W7-20261225-095959-664b.md) | W7 | builder | 1 | none | 2.43 | Accepted by gates and reviewer | `e23e754` |
| 2026-12-25 | [`20261225-100003-9acd`](2026-12-25-W9-20261225-100003-9acd.md) | W9 | verifier | 6 | 4 by the reviewer | 20.82 (a) | Passed; then waited for a human's review and signed commit | `ef29cfd` |
| 2026-12-25 | `20261225-143139-7335` | W12 | verifier | 3 | 2 by the reviewer | 12.36 | **Blocked**: protected files changed on `main` during the run | `8ff0796` |
| 2026-12-25 | [`20261225-162049-8dc3`](2026-12-25-W12-20261225-162049-8dc3.md) | W12 | builder | 2 | 1 by the reviewer | 4.75 | Accepted by gates and reviewer | `18f3b66` |
| 2026-12-27 | [`20261227-180202-e746`](2026-12-27-W13-20261227-180202-e746.md) | W13 | builder | 1 | none | 4.82 | Accepted by gates and reviewer | `110b59f` |
| 2026-12-28 | [`20261228-235344-0539`](2026-12-28-W17-20261228-235344-0539.md) | W17 | builder | 1 | none | 2.96 | Accepted by gates and reviewer | `a8f6e78` |
| 2026-12-28 | [`20261228-235344-53ea`](2026-12-28-W16-20261228-235344-53ea.md) | W16 | builder | 1 | none | 3.89 | Accepted by gates and reviewer | `c8ba08b` |
| 2026-12-29 | [`20261229-015632-d54c`](2026-12-29-W18-20261229-015632-d54c.md) | W18 | builder | 1 | none | 3.20 | Accepted by gates and reviewer | `e5eda9b` |

(a) One session was killed at its time limit and reported no figure. The factory then books the most it could have spent.
(b) A session was cut off before it reported a figure. What it used is missing here.

## How to read it

- **Role:** a *builder* writes the design, programs or tools. A *verifier* writes tests or proofs. The titles of the packages are in
  [packages.yaml](../../factory/packages.yaml).
- **Attempts** counts candidates, almost always one session of the agent that writes each; run `20261223-175921-bbca` began with the files of the run before it. Attempts can end without a judgement, for example at a usage limit, so the refused
  ones do not always add up.
- **Commit** is the first commit on `main` that names the run in its `Factory-Run` line. "-" means that there is none.
- **Blocked is not always lost.** 2 blocked runs have a commit: `20261223-061433-e94a` and `20261225-143139-7335`. Their work was finished
  or landed outside the loop.

## What the dollar figures mean

They are not a bill. The runs used a Claude subscription: the records of the blocked runs name its 5-hour and weekly limits. For such runs the
figure is what Claude Code reports as the equivalent of the usage ([factory/README.md](../../factory/README.md), "What it costs"). The records do
not say which prices it uses, and no invoice was compared. The figures cover the writing and the reviewing sessions of each run.

## Work outside the factory runs

AI wrote most of this work too, in sessions that Han led. They have no run record, and nobody recorded their number, length or cost, so
none is given here. This summary comes from the git history. Most of these commits name "Claude Code" or "Claude Opus 5.6" as co-author; two have
Codex as author. A commit without such a line does not mean that no AI took part.

| Work | When | What happened | Commits, examples |
|---|---|---|---|
| W0, repository and CI, and the factory itself | 22 to 23 December | Written in sessions, then attacked in two review rounds whose findings were fixed before the first run | `860e426` to `a61d2cc` |
| Architecture and instruction set, draft for gate G1 | 23 December | Drafted in sessions; Han accepted the gate | `c862753`, `bb0e60f` |
| W11, protocol judges and devices | 22 to 30 December | The judges for UART, SPI and I2C came with the factory; those for the later protocols with their scenarios | `8b7d05f`, `a84a7f8`, `8958320`, `a3c8ebb`, `7854420` |
| W8, layout | 25 to 26 December | Settings, power stripes, margins, and one change of the core for speed. GitHub Actions built the layouts | `418d4fa`, `6320971`, `61cd5fd`, `4b8a3c1` |
| Tests and proofs by hand | 26 to 27 December | Two protocols at once, the proof of the timing method, the proofs of the host link | `40e3d15`, `c00efdb`, `312e222`, `29d3d40`, `c144bcb` |
| W15, write-up and this log | from 26 December | Written in sessions from the results | `3ada0a6`, `5bd4c2d`, `ef97f1c`, `811a0f7` |
| Factory repairs and extensions | 23 to 30 December | Faults that runs had shown, faster checks, recovery, planning | `ad2e815`, `90a0778`, `127ff23`, `7854420` |
| W19 and W22, one repair and one tool | 29 to 30 December | No separate reviewer. Own entries: [W19](2026-12-29-W19.md), [W22](2026-12-30-W22.md) | `47dc8fa`, `93418d6` |
| Browser page | 30 December | A simulation of the chip in the browser, with its own tests | `7854420` |
| Runs on the layout netlist, with and without delays | 26 to 30 December | Scripts, cell models and logs are not in the repository. Part of the scripts that compare netlist and source came from Kiro with Claude Sonnet 5.6 and was then checked by Claude. [Results](../writeup/verification.md) | none |
| Readiness, publication and review | 30–31 December | Codex aligned the readiness checker with the completed packages, prepared the simulator site, checked the archived layout files and added a regression for the displayed pin timing. Han signed the readiness and publication commits. | `a435ad9`, `1856b59` |

## What is missing

- Details of the work outside the runs: prompts, number of sessions and cost were not recorded.
- 0 run that was still working, and 22 folders that hold a prompt and a workspace but no run record.
- The full run records. They are not in the repository, so a reader cannot check this table from the repository alone.
