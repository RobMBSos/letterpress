# Verdict: UART

Program `tools/core/uart.py`, commit 7230bad. Bench `bench_uart.py` with `uart_model.py`, by the other author. Points are those of `uart_scope.md`. "a of b" is checks that hold of checks made. All times are simulated, the clock of the chip is 59.995 MHz.

## First verdict, exactly as it came (seed `letterpress`, bench 64aaa48)

| Point | Result |
|---|---|
| 1 formats | 150 of 150, all 75, both directions |
| 2 rates | 112 of 112 fixed, 112 of 112 random, 28 of 28 slow, 60 of 60 classic |
| 3 what is sent | 30 of 30 |
| 4 what is heard | 320 of 320, and 16 of 16 limits |
| 5 both directions | 12 of 12 |
| 6 back to back | 16 of 16 |
| 7 damage, break | 12 of 12 breaks, **442 of 450 damages** (5N2, 5M2, 5S1.5, 6N1, 6S1.5, 7E2, 7S1, 8O2, all at 3 Mbaud) |
| 8 not a start | 10 of 10 |
| 9 break sent | 15 of 15 |
| 10 all values | 30 of 30 |
| 11 the host is late | 26 of 26 |
| 12 change without reload | 48 of 48 |
| 13 sigrok | all agree but for the damages, 351 of 389 |
| 14 CTS# | 6 of 6 |
| 15 RTS# | **16 of 17** |
| host note | **14 of 15** (rate at 4.5 Mbaud) |

Two tests of this run stopped by an error of the bench before they had judged all. They ran again after the first entry below.

## Errors of the bench, all found after its first run

1. A field was not set in the damage test, and a record was cancelled in a way that cocotb 2.1 does not allow. No check changed.
2. Breaks of n + 1.1 bits are not longer than a whole frame when the format has 1.5 or 2 stop bits, but 7 c asks for longer. They are longer now. 6 of the 8 first failures of point 7 and all the disagreements of sigrok came from this.
3. The rate of the sender was a mean over the slips of the edges, so the jitter of the start edge counted as an error of the rate. It is the slope of the edges now. The limit of 1 % is the same. This took back the failure of the host note at 4.5 Mbaud, and "+1.05 %" at 2.7 Mbaud with seed `core-3`.
4. A wait of less than a picosecond in the RTS# test: it stopped one case with seeds `core-2` and `core-3`, and after a first repair it never ended. It is rounded up now, and the case ran again.

Tests were added after the first run, to find the edges of the failures: `uart_after`, `uart_many`, `uart_map`, `uart_rate_map`. None was taken away.

## Final verdict

| Point | `letterpress` | `core-2` | `core-3` |
|---|---|---|---|
| 1, 2, 3, 5, 6, 8 to 12, 14 | all hold | all hold | all hold |
| 4, at the ends of the tolerance | 320 of 320 | **319 of 320** | 320 of 320, after entry 3 |
| 4, long and between the rates | **20 of 24, 81 of 82** | not run | not run |
| 7 damages | **449 of 450** | **448 of 450** | **445 of 450** |
| 7 d, 1 bit after a short break | **140 of 144** | **140 of 144** | **140 of 144** |
| 13 sigrok | all agree | all agree | all agree |
| 15 | **16 of 17** | **15 of 16**, and 4 of 4 of the case that ran again | the same |

Long runs (LONG=yes, one seed): 6 of 6.

**Point 4 fails** between about 2.5 and 2.95 Mbaud when the far end is at the fast end of the tolerance.

* 8N1 at 2 938 656 baud, far end +3.29 %: 1985 of 2000 bytes came. The first wrong one is number 51: byte 29h, start edge at 26973.3114 us, came as 4Ah, and then a framing error with 45h.
* 8E1 there, +2.98 %: 1993 of 2000. 8N1 at 2 795 985 baud, +3.29 %: 1978 of 2000. 8M1, +2.98 %: 1986 of 2000. 7O1 at 2 531 877 baud, +3.29 %, seed `core-2`: 198 of 200.
* 2000 bytes are right up to +2.00 % (2 938 656) and +2.25 % (2 795 985). The slow end is right, and at 3 Mbaud, 1 Mbaud and below both ends are right.

**Point 7 d fails** at 3 Mbaud when the far end is fast. After a break of just over a frame, n + 1.1 bits, and a high wire of 1 bit the next byte is wrong. Expected: right after 1 bit.

* 6N1, +3.64 %: byte 1Ch from 38494.4503 us, break of 8.1 bits from 38497.0235 us, high for 1 bit, byte 19h from 38499.9504 us. The host got a framing error with 16h in place of 19h, and the break after it was not told.
* 8N1, +3.29 %, a chain of such breaks: 66 of 80 items came.
* It needs 1.25 bits here, 0.85 with a far end without error, 0.5 with a slow one. It is right after breaks of n + 1.5 bits and longer, and at 1 Mbaud and 115200 baud.

**Point 15 in part.** While CTS# stops a block in the sender, RTS# does not go low: 2 ms after the host had read all it was still high. The host note says that the host can tell it only when the sender is idle. The sheet asks for low "when there is room". Nothing is lost, and it goes on when CTS# lets the block go.

**Works in part** by the sheet, with all of points 1 to 3, 5, 6, 8 to 14.

## Measured

* 64 bytes without a gap are right with a far end off by (asked: 4.81, 3.29, 2.72 %):

| | 5N1 | 8N1 | 9O1 |
|---|---|---|---|
| 3 Mbaud | -6.25 to +5.50 | -4.25 to +4.50 | -3.50 to +3.75 |
| 1 Mbaud | -6.25 to +7.00 | -4.25 to +4.75 | -3.50 to +4.00 |
| 115200 | not measured | -4.25 to +5.25 | -3.50 to +4.25 |

* These come from few bytes. The failures of point 4 show that a longer run can fail earlier.
* The rate sent is 0.008 to 0.025 % slow, of which 0.008 is the clock of the simulation.
* A low pulse of up to 84 % of a bit is no start. Breaks are sent in steps of 16 bits.
* A frame began at most 0.48 bits after CTS# went high, and at most 11 bits after it went low.
* Above 3 Mbaud (asked is 3/16 bit): 4 Mbaud fails only with a byte 1 bit after a short break, 4.5 Mbaud held all in this run, 5 Mbaud fails with a fast far end in 5N1, 6M1, 8N1 and 9O1.
* **The highest rate that keeps all points** with every far end that is allowed is therefore below about 2.5 Mbaud. 1 Mbaud is the highest one tried in all tests without a failure.

## The program with a mistake

`broken=True` turns TXD over. Every test that judges the sender fails, with "the wire is not high at the start". What is only heard stays as it was, with the failures of points 4 and 7 above, and `bench_check.py` tells those as "not as it should be".

## On the gates

The two tests of `uart_gates.*`, with Icarus on `test/gate_level_netlist.v`: 14 of 14, in 13 minutes. They are a little of points 2, 7, 14 and 15.

# Correction 1, commit a3ada6e

The program was corrected for the points 4, 7 d and 15. The bench ran with commit 4eb6daa and three seeds, also `uart_many`, `uart_map` and `uart_after`, which had found the failures.

## What changed in the bench, before the first full run

1. The host of the bench tells the chip that it has read also while CTS# is high. The new host note allows it and says how. Before, no way was given.
2. The number of words of the receiver and the sender with flow control is that of the new note.
3. New test `uart_held`: two blocks are held by CTS#, the host reads all, and RTS# has to go low (point 15). Then both blocks have to come (point 14).
4. The short version for the gates has two cases that failed before: 7 d at 3 Mbaud, and 60 bytes at 2 938 656 baud with the far end at +3.29 %. The first program fails the 7 d case in it, with 10 of 12 items.

No check was made weaker.

## Verdict

| Point | First program, final bench | Correction 1: `letterpress` | `core-2` | `core-3` |
|---|---|---|---|---|
| 1, 2, 3, 5, 6, 8 to 12, 14, host note | all hold | all hold | all hold | all hold |
| 4 tolerance and limits | **319 of 320** with `core-2`, 16 of 16 | 336 of 336 | 336 of 336 | 336 of 336 |
| 4 long, `uart_many` | **20 of 24** | 24 of 24 | 24 of 24 | 24 of 24 |
| 4 between the rates, `uart_map` | **81 of 82** | 82 of 82 | 82 of 82 | 82 of 82 |
| 7 damages | **449, 448, 445 of 450** | 450 of 450 | 450 of 450 | 450 of 450 |
| 7 d after a short break, and after other errors, `uart_after` | **failed after a break** | 216 of 216 | 216 of 216 | 216 of 216 |
| 15 | **in part** | 27 of 27 | 27 of 27 | 27 of 27 |
| 13 sigrok | all agree | 839 of 839 | 840 of 840 | 840 of 840 |
| 6 long at 1200 and 300 baud, and more than 65536 bytes, `LONG=yes` | 6 of 6 | 3 of 3 tests | not run | not run |

**3 Mbaud is right now for every point of the sheet and every far end that it allows**, in all that was tried with three seeds: all 75 formats, both ends of the tolerance, fixed and random rates from 300 baud up, and 2000 bytes without a gap at the rates where the first program failed. There is no lower rate to name.

**All that the sheet asks for works.**

## Measured

64 bytes without a gap are right with a far end off by (in %, the worst of three seeds, asked is in the last column):

| | 3 Mbaud | 1 Mbaud | asked |
|---|---|---|---|
| 5N1 | -6.25 to +7.50 | -6.75 to +7.50 | 4.81 |
| 8N1 | -4.25 to +5.25 | -4.50 to +5.25 | 3.29 |
| 8E1 | -3.75 to +4.75 | -4.00 to +4.75 | 2.98 |
| 9O1 | -3.50 to +4.25 | -3.75 to +4.25 | 2.72 |

* After a short break at 3 Mbaud the wire has to be high for 0.8 bits with the fastest far end, 0.4 without an error of the rate, 0.2 with the slowest. After a framing error it is 0.85 bits. The sheet allows 1 and 2. At 1 Mbaud 0.3 are enough.
* A low pulse of up to 60 % of a bit is no start (84 % with the first program). The sheet asks for 25 %.
* A frame began at most 1.14 bits after CTS# went high, which is in the frame before it or at its end, and at most 42 bits after it went low (11 with the first program). The sheet has no limit for that.
* Above 3 Mbaud, with 3/16 of a bit: 4 and 4.5 Mbaud held all points with three seeds. 5 Mbaud fails with a fast far end, 6 Mbaud at both ends. The host note says so.

The script around the long run was stopped by a time limit of the host after the first test. The simulator went on to the end. Its result file says 3 tests, no failure and no error, but the lines of the single points after the first test are lost.

## The program with a mistake

All 19 lists of tests fail as they should, for the reason that TXD is turned over, and what is only heard stays right.

## On the gates

`uart_gates.*`, Icarus, seed `letterpress`: 2 of 2 tests, 16 of 16 checks, in 16 minutes, with the two cases that failed before.

# Change of the judge after correction 1: silence is no rate

`uart_model.speed` took frames that follow each other with less than 0.3 bit between them as frames without a gap, and judged the rate from start to start. With flow control the chip leaves about 0.26 bit of silence after each frame at 500 kbaud, and the judge said "the rate is 486974 baud, 500000 were asked", although every edge inside the frames was right. That was an error of the judge. The wire is high in the stop bit and in idle, and idle may have any length, because each frame is timed from its own start edge, so a later start is no slower bit. Point 3 asks for the rate of the bits, point 6 has its own limit for the silence, one bit.

What it does now: if the starts come more than 1 % too late, the edges inside the same frames have to show that a bit is at most 1 % too long, and their rate is given. If those frames have too few edges to show it, it stays a failure. Starts that come more than 1 % too early stay a failure in any case. The silence is its own number, `gaps()`. The limit of 1 %, the place of each edge and the earliest start of the next frame are as before. `check_models_opus.py` has a test for both sides: 0.26 bit of silence passes, bits that are 1.3 % too long or too short are refused with and without silence.

No result above changes: each of them passed with the stricter reading.
