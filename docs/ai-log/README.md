# AI log: every finished run of the factory

An AI agent writes, automatic gates and a second AI session judge, and a person signs what is protected. This page lists all
27 runs that had finished when it was made, from 2026-12-23 to 2026-12-29, also those that failed. The other files in this folder are
the reports of single runs. Three refusals are told in full in [refusals.md](../writeup/refusals.md).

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

## What is missing

- Work outside the loop: planning, the factory itself, tests written in other sessions, layout builds and repairs after a run.
- 0 run that was still working, and 22 folders that hold a prompt and a workspace but no run record.
- The full run records. They are not in the repository, so a reader cannot check this table from the repository alone.
