# Earlier work: timed pin instructions, checked timing, proofs on the hardware

Date: 26 December 2026. This is a short search of public pages. It is not a patent opinion.

## What was looked for

- (a) A pin instruction names the exact cycle of the pin change or sample, relative to a deadline
  register, and waits for it by itself.
- (b) An assembler checks every path of the whole program, refuses it if a timed instruction can
  start too late, and writes a certificate with the spare cycles.
- (c) Formal proofs with no depth limit cover the hardware half on the RTL: an instruction in time hits its
  cycle, pins change at no other time, threads do not disturb each other.
- (d) Open source, and small enough for about 1 mm2 in 130 nm.

## How

A first search gave 27 works. A second reader opened every cited address again. 24 could be read.
Three could not: one page is gone (404) and two sites refused or did not answer. The second reader
then ran 10 more searches, most with other words: test equipment, pattern generators, avionics buses,
FPGA soft cores, quantum control, precision timed machines and competition entries.
The claims below come from each work's own documents. No proof was run again. For long documents
only the relevant parts were read. "Not seen" means not seen in those parts.

## Result

**The combination is not new.** One other public entry in the same competition (E1) describes all
four parts in its own form. A second (E2) comes very close. A third (E3) has a and b in almost
the form listed above. Other entries are not named here. Their names and links are in a search record that is not in this repository.

| Work | Year | Has | What differs |
|---|---|---|---|
| Entry E1, queue of pin events | 2026 | a, b, c, d | Pin events with absolute deadlines wait in a queue, so the instruction itself does not wait. A separate checker, not the assembler, covers every path and gives the smallest lead. Its authors say the checker has tests but no proof. Unbounded proofs cover late events, pin ownership and separation of its four threads, under stated conditions. |
| Entry E2, deadline register and period | 2026 | most of a; b, c, d | The wait ends on the exact cycle, but the pin instruction is the next one. The tool prints slack and refuses late programs. The chip checks the certificate again before a start. One proof joins checker and RTL. Two cores, not threads of one core. |
| Entry E3, RISC-V core with timed shifts | 2026 | a, b, d; part of c | One instruction waits, then drives or samples the pin. The certificate lists worst case and deadline for each wait, so spare cycles follow. One thread only. The instruction times are measured, not proved. |
| Entry E4, one-bit prefix on any instruction (found in the second search) | 2026 | a, d; part of b and c | A pinned instruction waits for a periodic timer. The assembler bounds the code between pinned instructions but does not count loops, and some programs get no bound. No refusal rule or certificate was seen. It has a proof by induction of the engine, for every program. The whole chip is not covered. |
| Entry E5, timer grid | 2026 | a, d; part of b and c | Like E4. Shows the worst slack and path for each timed instruction. Negative slack is an error; unknown cases are warnings unless a strict option is on. Separation of lanes is not proved. |
| Entry E6, timing contracts | 2026 | d; part of a, b, c | Counts instruction ticks. Written contracts are checked on every path without a stall, then on the RTL. |
| Entry E7, cycle budgets | 2026 | d; part of a, b, c | Budgets between points of a program, with certificates checked by a proof tool. Nested loops get no certificate. |
| Entry E8, event scheduler | 2026 | a, d | Late periodic and absolute events move to the next cycle. No timing check seen in its assembler. Proofs are bounded. |
| [XMOS timed ports, patent US 7,617,386](https://patents.google.com/patent/US7617386) | 2007 | a | A port moves data when the time equals its trigger time, and the thread is paused. Google shows it as active until November 2027, and says such dates are assumptions. |
| [XMOS timing analyzer](https://www.xmos.com/documentation/XM-001727-PC/html/) | about 2010 | part of b | Known from search summaries only: slack or violation per route, against requirements the user sets. A [public issue](https://github.com/xmos/lib_xua/issues/624) shows routes that leave out waits on channels. |
| [Ip and Edwards, deadline instruction](https://www.cs.columbia.edu/~sedwards/papers/ip2006processor.pdf) | 2006 | part of a | Waits for a timer; pin access is separate. Says a worst-case analysis is still needed. |
| [Kim, Patel and Edwards](https://www.cs.columbia.edu/~sedwards/papers/kim2009using.pdf) | 2009 | part of a and b | A model checker shows that code fits between deadline instructions. |
| [FlexPRET](https://www2.eecs.berkeley.edu/Pubs/TechRpts/2015/EECS-2015-181.pdf) | 2015 | part of a | Isolated threads and timed waits. A thread's turn can come some cycles after the deadline. |
| [Typed E code](https://research-explorer.ista.ac.at/record/4445), [timing certificates for assembly](https://www.csd.cmu.edu/sites/default/files/phd-thesis/CMU-CS-06-143.pdf) | 2004, 2006 | part of b | Timing checked before a program runs, but for tasks or a general policy, not for pins. |
| Quantum control: [eQASM](https://ar5iv.labs.arxiv.org/html/1808.02449), [ARTIQ](https://ar5iv.labs.arxiv.org/html/2210.14364), [qconform](https://arxiv.org/abs/2610.10427) | 2018 to 2026 | a, or part of b | Events at exact times. ARTIQ finds lateness at run time. qconform checks pulse programs before a run. |

Weaker matches: [RP2040 PIO with timestamps](https://www.cs.columbia.edu/~sedwards/papers/hui2023timestamp.pdf),
[BIO](https://www.bunniestudios.com/blog/2026/bio-the-bao-i-o-coprocessor/),
[proof of timing isolation](https://dspace.mit.edu/handle/1721.1/158084),
[Anvil](https://arxiv.org/abs/2503.19447),
[control-flow analysis patent application](https://data.epo.org/publication-server/rest/v1.2/patents/EP2369489NWA1/document.html).
The second search found no work outside the competition that has both a and b in full.

## What may be claimed

"In a short search on 26 December 2026 we found no public design in exactly this form: threads of
one core; one instruction that waits for its deadline and then changes or samples the pin; an
assembler that refuses a program unless every timed instruction starts in time and lists the spare
cycles; and proofs of the hardware half with no depth limit. The parts are known, and other public
entries reach similar results in other forms."

Use it only if each part is true of our final chip on the day it is used. This search did not
check our own chip.

## What must not be claimed

- That we are the first, the only one, or that the combination is new.
- That timed pins, deadline instructions, slack reports or timing certificates are our idea.
- That no other entry refuses late programs or has proofs with no depth limit.
- That other entries' proofs are weaker or wrong. We did not run them.
- That the design is free of patents.

## Not searched, or not settled

- The XMOS analyzer manual and the page of a time-predictable RISC-V core (MINOTAuR) could not be opened.
- One entry whose short description claims a proof of its timing is gone. Nothing is known about it.
- Several entries were seen only in search results or by keyword. Some mention timing certificates
  or static timing checks. More entries probably exist, and all can still change.
- Private work, paid papers, most patents, non-English pages, and tools of test equipment makers.
- Repository dates do not show when a page became public. No order of invention was worked out.
