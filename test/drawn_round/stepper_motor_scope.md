# STEP and DIR

There is no single step/dir timing standard. Use a real driver,
[TI DRV8825 Rev. F](https://www.ti.com/lit/ds/symlink/drv8825.pdf),
section 7.6, p. 7 and section 8, indexer operation. The controller drives
STEP and DIR. The enabled, awake driver advances one index on each rising
STEP. Use DIR high as positive, low as negative, starting from position zero.
There is no data reply. The driver, its mode and enable straps, supply,
current control, windings and all mechanics are external.

STEP frequency at most 250 kHz, high and low each at least 1.9 us.
DIR must be stable from 650 ns before to 650 ns after STEP rises.
No minimum frequency, fixed duty, acceleration or distance per step is
specified for the interface.

sigrok 0.5.3 stepper_motor reads rising edges. For each interval between
rises it reports the speed (reciprocal interval, rounded in steps/s) and
signed cumulative position after the earlier rise. It cannot show the
position after the last rise. Count that step in the model too. Do not
add a dummy step. sigrok checks neither widths nor direction timing.

## Works means

- Generate random moves in both directions with reversals, different
  rates and pauses. The driver accepts all pulses and reaches each target.
- sigrok reports exactly the expected intervals and positions through
  the penultimate step. The model also checks the final direction and count.

## Works in part means

- Only one direction, one rate or a limited move sequence works, with the
  same timing, position and decoder checks for that subset.
