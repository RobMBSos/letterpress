# Crossed I²C results

**First program 378dd31. Points 1 through 6 passed the digital tests. Point 7 passed ten-bit
addressing and arbitration on the address and write data. Arbitration
on the ACK of a read failed.** The supplemental tests below show that
failure separately from the original suite.

## Program correction 1

**Points 1 through 7 passed the digital tests.** The 1 MHz goal covers
the controller. The target was tested at 100 and 400 kHz.

Program bdb0b42, staged unchanged in 9b38b3c. The original model, main
bench, rival tests, runner and sigrok reader match 81f745f. Each row
covers core-1 through core-3 at 100, 400 and 1000 kHz unless specified.
Counts are passes / failures. The first results for 378dd31 and the
original bench errors appear after the extra checks.

| Check | 378dd31 | Correction 1 | Correction 1 sigrok transfers / annotations |
|---|---:|---:|---:|
| Main RTL | 102 / 0 | 102 / 0 | 2205 / 27486 |
| Rival on write data | 9 / 0 | 9 / 0 | 9 / 81 |
| Rival on read ACK | 0 / 9 | 9 / 0 | 9 / 81 |
| Short gate run at 400 kHz, core-1 | 1 / 0 | 1 / 0 | 3 / 37 |

The main per-seed counts match the seed table below. At the shared read
ACK the controller now reports LOST and leaves SDA released. The winner
reads 73 FF hex and supplies the only STOP. At 400 kHz the chip still
pulls SCL low from 1133.424 to 1816.812 ns after the ACK rise. It releases
SCL before the winner's next rising edge. This test checks the winner's
whole transfer and SDA release from the losing bit.

On core-1 the 4626-period means were 98.55, 378.02 and 872.03 kHz.
The fastest rates and ACK holds matched the table below. STUCK came
after 564.3 us at each rate. The short Icarus run took 498.39 s.

Both broken roles failed as intended at 400 kHz. With core-1 the
controller interrupted the address at 15629.288 ns and sigrok decoded
00 instead of 59 hex. The target missed 0x59. With core-3 the target
also ACKed 0x29 for a setting of 0x28. Sigrok found the extra ACK at
field 208. The commands under Repeating the checks still apply. Add
RIVAL=yes to the nine normal combinations for the two rival tests.

### Separate checks at STOP and repeated START

The first bench for these cases, 2827f97, failed to import the host
package before any pin activity. Commit c6c4680 corrected the import
order. It then gave **9 passes and 9 failures**. Holding SDA low before
a repeated START yielded LOST at the expected byte in all nine runs.
During STOP, all nine replies were OK where this bench expected LOST.
Sigrok matched 18 transfers and 162 annotations.

**Bench error.** I released SDA while SCL was still high. Under
UM10204 §3.1.4 that transition completes a STOP. At 1 MHz with core-1
SCL rose at 67482.924 ns and SDA at 70482.924 ns. The chip released
SDA 483.372 ns after SCL rose. The only other driver let go at 3000 ns.
There was no additional clock. The returned 0x0187 was correct.
Commit c69b0f9 checks for OK and those two resolved edges, including
the three-period delay, and retains LOST before repeated START.
All 18 corrected checks passed. The nine pairs of pin captures were
byte-for-byte identical. Sigrok again matched all 162 annotations.

**Continuing rival.** Commit eac4390 was frozen before its first run.
Both controllers write the same register pointer. The chip intends
STOP or repeated START and the other controller sends a zero, pulls
SCL low while SDA stays low and finishes three more bytes. This tests
the host note's additional guarantee. UM10204 §3.1.8 leaves a STOP or
repeated START against a data bit undefined.

| kHz | Chip SDA release on intended STOP, ns | Rival SCL falling edge, ns |
|---:|---:|---:|
| 100 | 4417.020 | 5300 |
| 400 | 1133.424 | 1200 |
| 1000 | 483.372 | 500 |

Times are relative to the rising SCL of the rival's first zero with
core-1. The rival wrote 63 40 14 hex. For both intended transitions
the checks require LOST at (0, 2), no further drive of either line
once released, intact data at the target, and one final STOP.
All 18 passed. Sigrok matched 18 transfers and 234 annotations.

Run `test/core_round/bench_i2c_boundary.sh` with each CORE_SEED and
I2C_KHZ combination above, then repeat with WINNER=yes for the
continuing rival. These cases are separate from RIVAL=yes.

## First and corrected runs

Bench 72f09ef, model d5a3333, program 378dd31. Verilator, CORE_SEED=core-1.
Run `I2C_KHZ=400 test/core_round/bench_i2c.sh`, then repeat with 100,
1000 and finally 400 with BROKEN=yes. The script runs sigrok on the
recorded transfers even on failure. The program was unchanged.

For core-1, each triplet gives **pass / fail / skip**. The first
bench had 13 tests. The corrected bench d6fe7c0 has 14, adding one
400 kHz service check. The sigrok columns count matched transfers and
annotations respectively.

| Run | First | Corrected | First sigrok | Corrected sigrok |
|---|---|---|---|---|
| 400 kHz | 3 / 9 / 1 | 13 / 0 / 1 | 283 / 3184 | 293 / 3278 |
| 100 kHz | 3 / 9 / 1 | 12 / 0 / 2 | 283 / 3184 | 292 / 3263 |
| 1 MHz controller | 3 / 6 / 4 | 9 / 0 / 5 | 150 / 2433 | 150 / 2433 |
| 400 kHz broken | 0 / 2 / 11 | 0 / 2 / 12 | address 00 for 59 hex | same mismatch |

All three original normal runs passed long_orders, combined and ten_bit. They
failed addresses, nacks, stretching, timeout_recovery, traffic and
arbitration. Both lower rates also failed target_address, target_memory
and target_mail. The 1 MHz run skipped the three target tests. All
three skipped smoke, reserved for the short run.

The broken run selected combined and target_address. SDA rose 233.352 ns
after SCL went high, at 15959.960 ns relative to capture start. That
interrupted the controller's address byte. The target did not ACK its
own address 0x59. Both tests also reported teardown errors.

## Bench faults and corrections in d6fe7c0

Only item 5 permits a pin action the first bench rejected. All byte,
ACK and timing limits in the sheet remain in force. Clause numbers
here refer to UM10204 rev. 7.

1. A pin watcher waiting on cocotb First had child tasks still cancelling
   at teardown. This affected all six failed controller tests and target_mail.
   Let cancellation finish before returning from the test. This is
   cocotb housekeeping and changes no protocol check.
2. target_address wrapped the list returned by own() in a second list.
   Pass it directly to the SPI writer. Finish the full scan on a mismatch
   to report all wrong addresses. The selected address must still be
   the only one to acknowledge under §§3.1.6 and 3.1.10 and sheet point 6.
   The host API defines how to write the list.
3. target_memory requested a zero hold, then tried to create a negative
   timer after a 1 ps settling step. Zero hold now changes SCL and SDA
   at the same instant. Table 11 gives a minimum data hold of zero
   after the SCL falling edge. The old test stopped before driving it.
4. Subtracting timestamps in binary floating point made exactly 4700 and
   500 ns appear short in arbitration at 100 kHz and 1 MHz. Use exact
   decimal nanoseconds from integer picoseconds with no tolerance.
   Table 11 tLOW still applies to every clock including arbitration.
5. The 400 kHz arbitration test flagged drive after loss although the
   winner completed and the loser reported LOST. The old check treated
   SCL and SDA identically. [UM10204 rev. 7 §3.1.8](https://www.nxp.com/docs/en/user-guide/UM10204.pdf)
   permits the losing controller to clock to the end of that byte.
   Retain the original observation, check SDA from the losing bit,
   both lines by ACK, every edge and all of the winner's data.
6. Added the explicit 1250 ns ACK setup check when the Fast target
   stretches Standard-mode SCL, from Table 11 note 4. The ordinary
   data setup and valid-time checks still run.
7. Added target_service to check the sheet point 6 mailbox promise just
   inside 20 us at 400 kHz, measuring IRQ assertion through actual SPI
   consumption. §3.1.9 defines stretching. The service bound comes from
   the host note.

## Seed coverage

All three seeds passed the same 12, 13 and 9 main RTL checks at 100,
400 and 1000 kHz, respectively. That gives 102 passes across nine runs.
sigrok matched 2205 transfers and 27486 annotations in these runs.
Each cell gives the number of matched transfers and annotations.

| Seed | 100 kHz | 400 kHz | 1 MHz |
|---|---|---|---|
| core-1 | 292 / 3263 | 293 / 3278 | 150 / 2433 |
| core-2 | 292 / 3339 | 293 / 3354 | 150 / 2509 |
| core-3 | 292 / 3375 | 293 / 3390 | 150 / 2545 |

The controller probes all 128 numbers, handles zero-length writes,
short orders and 256-byte reads and writes, and reports NACK at either
address and three data positions. Other cases exercise stretching
throughout transfers, ongoing traffic, stuck lines and recovery.
The 1 MHz goal applies only to the controller.

## Measurements on the corrected bench

The fastest and mean rates come from 4626 SCL periods per rate, a
256-byte write and a 256-byte read with core-1. The ACK hold is the
external target's stretch near the controller's 8.7 ms per-byte limit.
STUCK is the time to the SPI reply with a 550 us byte watchdog, including
START and host polling. BUSY was reported after 509.85 us for 500 us
patience on either line or both.

| Nominal kHz | Fastest kHz | Mean kHz | ACK hold ns | STUCK us |
|---:|---:|---:|---:|---:|
| 100 | 99.83 | 98.55 | 8595000 | 574.2 |
| 400 | 397.32 | 378.03 | 8662500 | 564.3 |
| 1000 | 983.53 | 872.07 | 8676000 | 564.3 |

The arbitration rival asserted START 100 ns after the chip. At 400 kHz
the chip lost on the first rising edge. It kept SDA released, drove SCL
from 1133.424 to 1816.812 ns after that edge, and released it before
the second rising edge at 2500 ns. The winner wrote 0x47 at register 8
without interruption and the chip returned LOST. This covers arbitration
while sending. The supplemental tests below cover a later disagreement. Simultaneous
STOP versus data or repeated START is undefined under §3.1.8.

The target ran at 100 and 400 kHz. A slow host caused a stretch with
48070.512 ns of ACK setup at 100 kHz. At 400 kHz, all four IRQ-to-consume
intervals were 19.618236 us without stretching. The test also read across
register wrap, changed the address and a register from the host, and
checked for spurious output enables during a second target's transfers.

## Repeating the checks

Use the repository root with the simulation and letterpress-sigrok
images present. The loop runs one simulator at a time.
The last two commands deliberately fail.

```sh
for seed in core-1 core-2 core-3
do
    for rate in 100 400 1000
    do
        CORE_SEED=$seed I2C_KHZ=$rate test/core_round/bench_i2c.sh
    done
done
GATES=yes I2C_KHZ=400 test/core_round/bench_i2c.sh
BROKEN=yes CORE_SEED=core-1 I2C_KHZ=400 test/core_round/bench_i2c.sh
BROKEN=yes CORE_SEED=core-3 FILTER=target_address I2C_KHZ=400 test/core_round/bench_i2c.sh
```

LABEL sets the suffix of build/i2c-LABEL. The default distinguishes
seeds, rates, the broken flag and gates. Each run writes sim.log,
pins.jsonl and sigrok.log there. The tapes carry actual digital edges
in ps and expected events. To repeat the second reading, run
`python3 test/core_round/read_i2c.py PATH/TO/pins.jsonl` in the
letterpress-sigrok image. sigrok samples the two wires at 100 MHz.
The timing judge uses the edge times directly.

## Negative controls and gates

At 400 kHz core-1 again failed both selected broken tests after the
bench fixes. The full scan found no ACK at any address including the
selected 0x59. With core-3 the selected address was 0x28 and the broken
target also ACKed 0x29. Both the model and sigrok caught that extra
ACK. In the sigrok addr-data row it was field 208 counting from zero.

The first short gate run used 72f09ef and core-1 at 400 kHz. Icarus
passed smoke in 379.86 s, with the other 12 tests skipped. sigrok matched
3 transfers and 37 annotations. The controller read one register after
a repeated START. The target read across wrap and accepted a write
reported to the host. This run covers logic. Analog levels, loading,
rise and fall times and spike rejection still require hardware.

## Supplemental arbitration checks, point 7 in part

Run `CORE_SEED=core-1 I2C_KHZ=400 RIVAL=yes test/core_round/bench_i2c.sh`
and repeat at 100 and 1000. These runs return failure on this program.
Use FILTER=write_data or FILTER=read_ack to isolate one case.

These are separate from the main counts. The two controllers start
100 ns apart, agree on the address and differ later. Each row gives the
first and corrected pass / fail counts for core-1. The chip program
remains 378dd31. The corrected runs with core-2 and core-3 gave the
same verdicts. Across nine combinations, write_data passed nine times
and read_ack failed nine times, each with a premature STOP in sigrok.

| kHz | First f04b7e9 | Corrected c29e645 | First write handover period ns |
|---:|---|---|---:|
| 100 | 0 / 2 | 1 / 1 | 9117.020 |
| 400 | 0 / 2 | 1 / 1 | 2433.424 |
| 1000 | 0 / 2 | 1 / 1 | 983.372 |

On the write, the chip sent 0x88 while the rival sent 0x08. The chip
reported LOST. The rival finished writing 0x47 at register 8. The first
rival counted its own minimum LOW from the earlier synchronized falling
edge (§3.1.7), clocking too soon after takeover. The corrected rival
keeps the minimum rising-edge interval from Table 11 even after a short
HIGH. The period check itself did not change. The write now passes.

On the read both versions failed. The chip requested one byte, the
rival two. The chip released SDA to NACK 0x73 while the rival ACKed.
At this bit the chip should see LOW, report LOST and leave SDA released
(§§3.1.6 and 3.1.8). Instead it returned OK, pulled SDA low again and
sent STOP during the winner's next byte. sigrok saw Stop at field 15
where it expected Data read FF. The winning controller's byte value
alone would miss this because the idle wire also reads high. All times
below are ns relative to the rising edge of the shared ACK.

| kHz | Chip asserted SDA | STOP |
|---:|---:|---:|
| 100 | 5817.132 | 14584.500 |
| 400 | 1600.128 | 3800.304 |
| 1000 | 750.060 | 1650.132 |

## The gates again, on the repaired layout

The layout was repaired on 1 January 2027: 30 buffers more, the same logic ([why](../../docs/VERIFICATION.md#slow-edges-and-heavy-loads-in-the-layout)). The short part ran again on its netlist, `gate_level_netlist.v` with the SHA-1 `2f6a56cfd3bdf7e2e747f9b18ccd6eabf52b3afc`. All gate results above are from the netlist before the repair, `b3b2afbff64fa299c31cfbe2df8202fcaddeba01`.

`GATES=yes test/core_round/bench_i2c.sh`, Icarus, core-1 at 400 kHz: the smoke test passed, the other 13 are left out on the gates. sigrok matched 3 transfers and 37 annotations, as before.
