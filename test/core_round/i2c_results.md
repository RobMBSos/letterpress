# Crossed I²C results

## First run, before corrections

Bench 72f09ef, model d5a3333, program 378dd31. Verilator, CORE_SEED=core-1.
Run `I2C_KHZ=400 test/core_round/bench_i2c.sh`, then repeat with 100,
1000 and finally 400 with BROKEN=yes. The script runs sigrok on the
recorded transfers even on failure. Counts below are the original results.

| Run | Pass | Fail | Skip | sigrok transactions | Annotations |
|---|---:|---:|---:|---:|---:|
| 400 kHz | 3 | 9 | 1 | 283 | 3184 |
| 100 kHz | 3 | 9 | 1 | 283 | 3184 |
| 1 MHz controller | 3 | 6 | 4 | 150 | 2433 |
| 400 kHz broken | 0 | 2 | 11 | failed | first address 00 instead of 59 hex |

All three normal runs passed long_orders, combined and ten_bit. They
failed addresses, nacks, stretching, timeout_recovery, traffic and
arbitration. Both lower rates also failed target_address, target_memory
and target_mail. The 1 MHz run skipped the three target tests. All
three skipped smoke, reserved for the short run.

The broken run selected combined and target_address. SDA rose 233.352 ns
after SCL went high, at 15959.960 ns relative to capture start. That
interrupted the controller's address byte. The target did not ACK its
own address 0x59. Both tests also reported teardown errors.

## Bench faults and corrections

1. A pin watcher waiting on cocotb First had child tasks still cancelling
   at teardown. This affected all six failed controller tests and target_mail.
   Let cancellation finish before returning from the test.
2. target_address wrapped the list returned by own() in a second list.
   Pass it directly to the SPI writer. Finish the full scan on a mismatch
   to report all wrong addresses.
3. target_memory requested a zero hold, then tried to create a negative
   timer after a 1 ps settling step. Zero hold now changes SCL and SDA
   at the same instant, as the model allows.
4. Subtracting timestamps in binary floating point made exactly 4700 and
   500 ns appear short in arbitration at 100 kHz and 1 MHz. Use exact
   decimal nanoseconds from integer picoseconds with no tolerance.
5. The 400 kHz arbitration test flagged drive after loss although the
   winner completed and the loser reported LOST. The old check treated
   SCL and SDA identically. [UM10204 rev. 7 §3.1.8](https://www.nxp.com/docs/en/user-guide/UM10204.pdf)
   permits the losing controller to clock to the end of that byte.
   Retain the original observation, check SDA from the losing bit,
   both lines by ACK, every edge and all of the winner's data.

Also measure Table 11 note 4 on the stretched Standard-mode ACK and
exercise mailbox service just inside the documented 20 us at 400 kHz.
