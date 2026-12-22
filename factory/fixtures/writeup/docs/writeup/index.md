# Write-up (fixture for the `claims` gate)

The counter limit is proved for all time, see [the proof](../../formal/limit.sby).
Up to 15 cycles we also checked it without induction, in [a bounded run](../../formal/short.sby).
The adder is tested on two numbers ([test](../../test/adder.txt)). It was not tested on negative ones.

- The layout has not been verified in silicon.
