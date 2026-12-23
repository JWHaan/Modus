# Architecture (fixture for the `spec` gate)

An example of the expected form. The answers are not those of the chip.

## Module interfaces

| Module | File | Ports |
|---|---|---|
| `pin_regs` | `src/pin_regs.v` | `clk`, `rst_n` (low resets), `we`, `next[7:0]`; `pins[7:0]` takes `next` at the clock edge that sees `we` |

## Question 1: Encoding

Every instruction fits in one 16-bit word except the two that need a full 16-bit constant. Those carry the constant in a second word, which costs one more slot. Large periods such as 521 clocks therefore need no register, and the short form of the deadline step reaches 4095 clocks.

## Question 2: Queue depth

Each thread has a queue of four pin actions. When the queue is full the thread waits in its slot until the oldest action has left. Waiting does not move any deadline, so a full queue can delay later code but can never change the time of an action that is already queued.

## Question 3: Missed deadlines

A deadline is late when its signed 16-bit distance from the counter is zero or negative at the moment the action is accepted. Distances of up to 32767 clocks are in the future. A late action is dropped, the pin keeps its value, and the sticky fault flag of the thread is set.

## Question 4: Input delay

Two flip-flops synchronise every input, so an edge is seen two clocks after the clock edge that first sampled it. The recorded timestamp has these two clocks subtracted. An outside edge may still fall anywhere inside one clock, which leaves one clock of uncertainty that no design can remove.

## Question 5: Open drain

The value and the direction of a pin are registers that change on the same clock edge. For an open-drain pin the value register stays at zero and only the direction changes, so releasing the line can never drive it high, not even for a short time between two edges.

## Question 6: Fast loops

One bit of low-speed traffic lasts 40 clocks, which is ten slots for one thread. The transmit loop needs eight of them, including the count of equal bits. The reply must start within 7.5 bit times, and the check of the received packet ends two bit times before that limit.

## Question 7: Timing checker

The checker follows every path through the program and adds the slots between two deadlines. Loops need a bound that the programmer writes next to the label. A wait for an edge resets the known time to the edge, and a wait for a full queue counts with its worst case.
