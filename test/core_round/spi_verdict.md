# Verdict: SPI

Program `tools/core/spi.py`, commit c389952. Bench `bench_spi.py` with `spi_model.py`, by the other author. Points are those of `spi_scope.md`. "a of b" is checks that hold of checks made. All times are simulated, the clock of the chip is 59.995 MHz.

## First verdict, exactly as it came (seed `letterpress`)

The first run, with bench babe299, had two errors of the bench in it and was stopped in point 3:

| Test | Result |
|---|---|
| short version | 2: **0 of 1**; 8: 4 of 4; 10: 3 of 3; 12: 3 of 3; 16 a, b: 2 of 2; 16 d: **0 of 1** |
| modes and orders | 1: 96 of 96; 2: 24 of 24; 5: 96 of 96 |
| words of 4 to 32 bits | 2: **2 of 4**; 4: 116 of 116 |
| length | 3: **5 of 8**, then stopped |

The second run, with entries 1 to 3 below corrected, is the first one that went through:

| Point | Result |
|---|---|
| 1 modes, 2 shape, 3 length, 4 words, 5 orders | 96 of 96, 34 of 34, 52 of 52, 116 of 116, 96 of 96 |
| 6 select times, 7 three selects, 8 mixed, 9 clocks | 105 of 105, 3 of 3, 154 of 154, 29 of 29 |
| host note | 5 of 5 |
| 10 target modes | 75 of 75, and **4 of 10** long ones |
| 11 MISO, 12 cut anywhere, 13 command, 14 limits | 60 of 60, 223 of 223, 48 of 48, 100 of 100 |
| 15 with the flash | a, b, c, e: 60 of 60; d: **5 of 12** |
| 16 a names and status | **23 of 31** |
| 16 b, c, d, e, f, g | 29 of 29, 4 of 4, 41 of 41, 18 of 18, 2 of 2, 30 of 30 |
| 16 WEL while it works | **0 of 2** |
| 16 in random order, 17 limits | 160 of 160, 14 of 14 |

## Errors of the bench, all found after its first run

1. A quarter of a period was asked to the picosecond. The divider 65536 / 21845 is 3 ps short of it. It is 99.9 % of a quarter now.
2. A block had too short a time for its reply: the clock may pause between words.
3. One check had asked for BUSY and WEL together. WEL during the work is a check of its own now (WB 8.5.13). It is not gone, and it fails.
4. In 15 d the host of the bench first reads its buffer back and then asks for BUSY. A flash that is 40 times as fast was done by then, and after a long program the real one too. BUSY after a program is asked for only with the times of the part and at most 100 bytes now. BUSY after an erase is checked in all.
5. The long ones of point 10 compared a count that was read before the last words had been counted.
6. The lines for sigrok after 90h with address 1 were in the wrong order.

Entry 1 makes a check 0.1 % wider. Entry 4 takes the question for BUSY away where this host can not see it. Nothing else is weaker. `spi_tgt_many` was added: 200 transfers in each style and mode at the clocks of the host note.

## Final verdict

| Point | `letterpress` | `core-2` | `core-3` |
|---|---|---|---|
| 1 to 8, host note | all hold | all hold | all hold |
| 9 clocks | 29 of 29 | 29 of 29 | **28 of 29** |
| 10 to 14 target | all hold | all hold | all hold |
| 15 with the flash | all hold | all hold | all hold |
| 16 a names and status | **22 of 30** | **22 of 30** | **22 of 30** |
| 16 WEL while it works | **0 of 2** | **0 of 2** | **0 of 2** |
| the rest of 16, and 17 | all hold | all hold | all hold |
| 18 sigrok, `spi` and `spiflash` | all agree | 134 of 134 | 134 of 134 |

**Point 16 a fails for 90h when it is read on.** WB 8.5.23: the two bytes come again and again for as long as the clock runs. Asked: EFh 13h EFh 13h EFh 13h after address 0, 13h EFh and so on after address 1. The first two bytes are right in both cases. What comes after them is something else, from byte 8 of the select on. All 8 tries, both modes.

**Point 16, WEL.** WB 8.5.13: the status is 3 (BUSY and WEL) while it works, and WEL is cleared when the work is done. Asked: 3. Came: 1. It is 0 after the work, as it should be.

**Points 2 and 9, one clock of the chip.** At 132.5 kHz (period 7546.5 ns) in mode 2, MOSI stands still for 1883.5 ns before the edge that takes it, at 35102.841 us, seed `core-3`. A quarter of a period is 1886.6 ns. This is the rounding of the divider to whole clocks of the chip. No bit was wrong. All other clocks that were tried are inside of the 99.9 %.

**The controller works**, but for that one clock. **The generic target works**, with the clocks below. **The small memory works in part.**

## Measured

Highest clock in kHz with every transfer right / the first step with an error, the lowest of three seeds. MISO has to be right 5 ns before it is taken.

| | modes 0 and 2 | modes 1 and 3 |
|---|---|---|
| receive | 8500 / 9000 | **4000 / 4500** |
| stream, delayed, packed | 5500 / 6000 | **4000 / 4500** |
| command | 1375 / 1500 | 1375 / 1500 |

* The host note says that all modes passed at 4 MHz, 1.25 MHz for command. That is right: 200 transfers each at that clock and below, all right. In modes 1 and 3 there is no room above it.
* The note gives sample points of 8000 for receive, and 6000 for stream and delayed. These hold for modes 0 and 2 at most, and 6000 failed here also there. The note does not say that they are for some modes only.
* Memory, both modes: 9Fh and 90h 1125 / 1250, 05h 1250 / 1375, 03h 1375 / 1500, 0Bh 5500 / 6000. At the 500 kHz of the note all is right. BUSY lasts about 225 us, with the time of asking.
* Shortest lead at 4 MHz 200 to 400 ns, shortest idle 200 to 700 ns, packed 1200 ns. All below what the note asks for.
* MISO is off at most 50 ns after the end of select, 200 are allowed.
* Controller at 15 MHz: tL is 1020 to 3584 ns and tT 1018 to 2439 ns longer than asked, tI at least 175 us with this host, which teaches a new configuration for each select.

## The program with a mistake

`broken=True` turns the levels of the data over. All 81 tests that were tried with it fail, for these reasons: the first word is wrong (controller and target), or the memory never answers and never gets busy, because it reads another command.

## On the gates

`GATES=yes`, `spi_gates.*`, seed `letterpress`, Icarus: 5 of 5 tests, 14 of 14 checks (points 2, 8, 10, 12, 16 a, b, d), in 24 minutes: controller 8.0, target 1.9 + 3.2 + 2.1, memory 8.6. The two faults of the memory are not part of this short version, because it asks for 9Fh and not for 90h, and does not look at WEL while the work goes on.

# Correction 1, commit f60050e

The program was corrected for 90h read on, for WEL during the work, and for MOSI a quarter of a period before the edge. The bench ran with commit e4588e7, as a whole, with three seeds and sigrok.

## What changed in the bench, before the first run

1. **MOSI is judged with the full quarter of a period again**, before and after the edge. The 99.9 % of entry 1 above are gone. Only 1 ps is left, because the times of the simulator are whole ps.
2. **The clock that is expected follows the rule of the new host note**: 8 ticks for a bit when CPHA is 0 and the divider is not even, else 4. The new clocks are nearer to what was asked, and the old rule would have called them too fast. That no clock is faster than asked is still checked against the asked one.
3. The short version for the gates has two more points: 90h read on for five bytes, and WEL during the work.

After the run only the reader of the results changed, for `WRONG=yes`: `spi_tgt_limits` and `spi_ctl_flash` were not tried with the mistake before and had no reason, or that of another test, in its list.

## Verdict

| Point | First program, final bench | Correction 1: `letterpress` | `core-2` | `core-3` |
|---|---|---|---|---|
| 1 to 8, 10 to 15, 17, host note | all hold | all hold | all hold | all hold |
| 9 clocks | **28 of 29** with `core-3` | 29 of 29 | 29 of 29 | 29 of 29 |
| 16 a names and status | **22 of 30** | 30 of 30 | 30 of 30 | 30 of 30 |
| 16 WEL while it works | **0 of 2** | 2 of 2 | 2 of 2 | 2 of 2 |
| the rest of 16 | all hold | all hold | all hold | all hold |
| all checks | | 1703 of 1703 | 1703 of 1703 | 1703 of 1703 |
| 18 sigrok, `spi` and `spiflash` | all agree | 134 of 134 | 134 of 134 | 134 of 134 |

**All that the sheet asks for works**: the controller up to 15 MHz, the generic target at the clocks of the note, and the small memory at its 500 kHz.

## Measured

Highest clock in kHz with every transfer right / the first step with an error, the lowest of three seeds:

| | modes 0 and 2 | modes 1 and 3 |
|---|---|---|
| receive | 8500 / 9000 | 4000 / 4500 |
| stream, delayed, packed | 5500 / 6000 | 4000 / 4500 |
| command | 1375 / 1500 | 1375 / 1500 |

* The new note says the same, and names the modes now. In modes 1 and 3 its 4 MHz have no room above them.
* Memory, modes 0 and 3: 9Fh 1125 / 1250, 90h and 05h 1250 / 1375, 03h 1375 / 1500, 0Bh 5500 / 6000. BUSY lasts about 226 us, with the time of asking.
* Shortest lead at 4 MHz 200 to 400 ns, shortest idle 200 to 700 ns, packed 1300 ns. The note asks for more.
* MISO is off at most 50 ns after the end of select, 200 are allowed.
* Controller: tL is 935 to 3900 ns and tT 1018 to 2476 ns longer than asked.

## The program with a mistake

All 109 tests of the bench were tried with `broken=True`. All fail, and each for a reason that the mistake makes.

## On the gates

`GATES=yes`, `spi_gates.*`, seed `letterpress`, Icarus: 5 of 5 tests, 16 of 16 checks, in 16 minutes. 90h read on and WEL during the work are in it now, and both are right.

# Change of the bench after correction 1: what sigrok says after an unknown command

A repeat of 399fa1c with another seed, by somebody else, held all 1719 checks, and 133 of 134 readings by sigrok. The one that differed is an error of the bench. In `spi_mem_random` a raw order sent `FF 95 06`. The decoder `spiflash` does not know FFh and takes the next byte for a command, inside of the same select, so it printed "Write enable" for the last byte. The chip and the model ignore it, as a memory has to. `spi_model.printed` follows the decoder now. The bytes behind an unknown command stay as random as before, because a chip that takes one of them for a command has to be found. `check_models_opus.py` lets sigrok itself read five such orders in two modes. No check of the chip changed.

# The gates again, on the repaired layout

The layout was repaired on 1 January 2027: 30 buffers more, the same logic ([why](../../docs/VERIFICATION.md#slow-edges-and-heavy-loads-in-the-layout)). The short part ran again on its netlist, `gate_level_netlist.v` with the SHA-1 `2f6a56cfd3bdf7e2e747f9b18ccd6eabf52b3afc`. All gate results above are from the netlist before the repair, `b3b2afbff64fa299c31cfbe2df8202fcaddeba01`.

`spi_gates.*`, Icarus, seed `letterpress`, program f60050e: 5 of 5 tests, 16 of 16 checks, as before.
