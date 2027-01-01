# Verdict: UART, SPI controller and I2C controller at once

**Up to 1 Mbaud all three run at the same time on one chip, with one load, and nothing is lost.** UART in both ways and I2C at 100 or 400 kHz keep 100 % of the speed that they have alone. SPI takes what is left of the port of the host: 97 % of its speed at 115200 baud, 1 MHz and 100 kHz, and about half at 1 Mbaud, 15 MHz and 400 kHz. No edge of SPI or I2C moves by a single clock because of the others.

From 2 Mbaud on the 10 MHz port of the host is too slow for all three. With flow control RTS# then holds the far end back and nothing is lost. Without flow control bytes are lost at 3 Mbaud.

This is the state after UART correction 2. The first verdict, with two faults of the UART, is below as it came.

Bench `bench_together.py`, with the plan of `together_host.md`. The judges are those of the three benches, unchanged. All times are simulated, the clock of the chip is 59.995 MHz. The host has a 10 MHz port and starts the next transfer at once.

# After UART correction 2

Programs `tools/core/uart.py` e6e4e1f, `spi.py` f60050e and `i2c.py` bdb0b42. The host does what the note of the UART says: the order is in data memory, one word goes to the mailbox, and anything may come between the new limit and the word for RTS#. It has no way around a fault any more.

One load: **460 of 512 words** with flow control, **399** with the plain UART.

| Part | `letterpress` | `core-2` | `core-3` |
|---|---|---|---|
| 1 one load, no word lost, no order refused | all hold | all hold | all hold |
| 2 all rates, 115200 to 3 Mbaud | 43 of 43 | 43 of 43 | 43 of 43 |
| 2 limits | 22 of 22 | 22 of 22 | 22 of 22 |
| 2 slow host | 17 of 17 | 17 of 17 | 17 of 17 |
| 2 mixed formats, pauses, CTS# | 12 of 12 | 12 of 12 | 12 of 12 |
| 2 the plain UART, 115200 and 1 Mbaud | 30 of 30 | 30 of 30 | 30 of 30 |
| 2 first fault: the order at every moment | 10 of 10 | 10 of 10 | 10 of 10 |
| 2 second fault: a late word for RTS# | 27 of 27 | 27 of 27 | 27 of 27 |
| 2 a third order is refused, and seen | 12 of 12 | 12 of 12 | 12 of 12 |
| 3 edges | **184 of 189** | **184 of 189** | **187 of 189** |
| 4 one changes, two go on | 12 of 12 | **11 of 12** | **11 of 12** |
| 5 one tape, mistakes, sigrok | 20 of 20, 25 of 25 | 20 of 20, 25 of 25 | 20 of 20, 25 of 25 |
| 6 gates, both kinds of UART | 10 of 10 | | |

Edges of `letterpress` are from the second run, see the error of the bench below.

## Both faults are gone

* **The order.** The word for a second block came at 48 moments (24 at 115200), from half a frame before the last frame of the first block to one frame after its end, at 115200, 500k, 1M, 2M and 3M baud, with and without flow control. None was wrong.
* **The late word.** The host wrote the new limit, and ffff came from 20 frames before to 60 frames after the ring was at that limit, at 115200, 1M and 3M baud. The ring never overran, all bytes came, and RTS# went low when there was room.
* **A third order** is refused as the note says: control word 3 is 2 without flow control, word 62 holds its place plus one with it. The wire does not change, the two before it come, and it comes when it is sent again.

## Each no, and why

1. **The rate, `change` with `core-2` and `core-3`.** Asked 334229 baud, the judge says 326809. Asked 115200, it says 113864. The bits are right: 333770 to 334102 and 115154 to 115191 baud in the frames. With flow control the sender leaves about 0.65 us of silence after a frame, and after some of them 2 to 2.7 us. The judge takes a gap of less than 0.3 bit for none, so it counts the silence as a slow rate. A line may be still for as long as it likes, so this is no fault on the wire. But it is not "without a gap" either, so it stays a no. Before the correction it was about 0.5 us.
2. **Edges of the UART with flow control.** Three of the noes with `letterpress` and with `core-2`. Frames of a block moved by up to 80 clocks (1.3 us) together, and by up to 72 alone. Before the correction it was 24. The sender serves its own word for RTS# between two frames, and the port decides when that word comes. With RXD still it is 0, and without flow control it is 0.
3. **Plain UART at 3 Mbaud with SPI at 15 MHz and I2C at 400 kHz.** Two noes with each seed: the ring overran, for example 220 of 485 bytes came. The port of the host can not read the ring in time, and without RTS# nothing holds the far end back. This is the limit of the host, not of the program. Alone it holds at the same rate.

SPI and I2C had no failure in any run.

## The judge of the UART changed after this

The author of the judge (`uart_model.py`, Claude Opus 5.6) changed it in 6805ce9. Silence after a frame is no slower bit, because each frame is timed from its own start edge. If the starts come more than 1 % too late, the edges inside the same frames now have to show that the bits are right. The limit of 1 % for the bits is as before. The reason is in [uart_verdict.md](uart_verdict.md).

The part `change` ran again with the new judge and three seeds: 12 of 12, **11 of 12** and **11 of 12**. **The two noes stay.** The new judge wants to know the length of a bit to 0.2 % before it takes the edges as a proof, and in these two cases it has few frames:

| Asked | Frames, edges | From start to start | A bit is too long by | Known to |
|---|---|---|---|---|
| 334229 baud, `core-2` | 27, 117 | 326809 | 0.017 % | 0.246 % |
| 115200 baud, `core-3` | 25, 79 | 113864 | 0.009 % | 0.431 % |

So no fault of the program is seen here, but by the rule of the judge it is not proved either.

A remark for later: the judge could ask that the difference and its uncertainty together stay below 1 %. Here they are 0.263 % and 0.440 %, so both cases would hold. It was not changed a second time after the results were known.

With the same benches merged, tape, mixed, rates, plain and edges ran again with `letterpress`. The results are those of the table above.

## The plain UART

Most users will take this one. At 115200 and at 1 Mbaud, with SPI at 1 and 15 MHz and I2C at 100 and 400 kHz, all bytes came both ways, at 100 % of the speed alone. There is no silence between the frames of a block. Between two blocks of a stream there are 1.47 us at 1 Mbaud. For 2 Mbaud and more together with the others use flow control. The plain one was not tried together at 2 Mbaud.

## Speed, all three at once

kB/s on the wires, seed `letterpress`, with flow control. In brackets SPI against SPI alone. Alone: UART out 11.5, 91.3 and 224.2, in 11.5, 99.8 and 234.5. SPI 89.1 at 1 MHz and 226.1 at 15 MHz. I2C 10.6 and 40.5. Together the count begins a little later, because all three start in the same moment. The percentages do not have this.

| UART, SPI, I2C | UART out | UART in | RTS# high | SPI | I2C | port busy |
|---|---|---|---|---|---|---|
| 115200, 1 MHz, 100 kHz | 11.2 | 11.5 | 0 % | 82.8 (97 %) | 10.4 | 48 % |
| 115200, 1 MHz, 400 kHz | 11.2 | 11.5 | 0 % | 75.3 (90 %) | 39.6 | 62 % |
| 115200, 15 MHz, 100 kHz | 11.2 | 11.5 | 0 % | 213.4 (90 %) | 10.4 | 91 % |
| 115200, 15 MHz, 400 kHz | 11.2 | 11.5 | 0 % | 176.1 (73 %) | 39.6 | 91 % |
| 1 Mbaud, 1 MHz, 100 kHz | 88.7 | 99.8 | 0 % | 73.5 (88 %) | 10.2 | 72 % |
| 1 Mbaud, 1 MHz, 400 kHz | 88.7 | 99.8 | 0 % | 64.0 (79 %) | 38.9 | 80 % |
| 1 Mbaud, 15 MHz, 100 kHz | 88.7 | 99.8 | 0 % | 149.4 (65 %) | 10.2 | 98 % |
| 1 Mbaud, 15 MHz, 400 kHz | 88.7 | 99.8 | 0 % | 112.1 (52 %) | 38.9 | 98 % |
| 3 Mbaud, 1 MHz, 100 kHz | 186.5 | 197.7 | 34 % | 51.7 (64 %) | 9.9 | 98 % |
| 3 Mbaud, 1 MHz, 400 kHz | 182.5 | 184.7 | 39 % | 37.3 (55 %) | 34.0 | 100 % |
| 3 Mbaud, 15 MHz, 100 kHz | 192.0 | 208.0 | 31 % | 64.0 (28 %) | 9.9 | 100 % |
| 3 Mbaud, 15 MHz, 400 kHz | 166.7 | 182.0 | 40 % | 58.7 (27 %) | 34.6 | 100 % |

**The strict rule of the bench still says no everywhere:** each of the three needs at most 1 % more time than alone. Up to 1 Mbaud UART and I2C hold it, and SPI misses it at every rate that was tried. The clock of a controller may rest, so nothing is lost by it. At 2 Mbaud with SPI at 1 MHz and I2C at 400 kHz RTS# was high for 17 % of the time.

## On the gates

`test/gate_level_netlist.v` with Icarus: 10 of 10, once with flow control and once without. 24 characters out and 40 in at 3 Mbaud, two selects at 15 MHz and 11 events of I2C at 400 kHz.

**Again, on the repaired layout.** The layout was repaired on 1 January 2027: 30 buffers more, the same logic ([why](../../docs/VERIFICATION.md#slow-edges-and-heavy-loads-in-the-layout)). The short part ran again on its netlist, `gate_level_netlist.v` with the SHA-1 `2f6a56cfd3bdf7e2e747f9b18ccd6eabf52b3afc`. The run above and the one of the first verdict are from the netlist before the repair, `b3b2afbff64fa299c31cfbe2df8202fcaddeba01`.

`bench_together.sh gates`, Icarus, seed `letterpress`: 10 of 10, once with flow control and once without, as before.

## Error of the bench, found after its first run on this UART

With `letterpress` the first run had 168 of 189 in edges and 7 of 10 in the order at every moment. The new check for silence in the blocks of the plain UART took the block size of the streams, and these tests send blocks of 24 and 6 frames. So the pause between two blocks counted as silence in one. With this corrected the order holds 10 of 10. The edges gave 184 of 189, and the overrun above, which the wrong check had hidden, is two of these. All other parts of `letterpress` are from the first run.

Later two lines were added that only measure: the rate in the frames with the silence after them, and why a user stopped. The cases with a no ran again with them, with the same noes.

## Not done

* The plain UART at 2 Mbaud next to the others.
* I2C at 1 MHz, a second controller on the bus and a target that stretches, while the others work. SPI and I2C as targets next to the others.
* A stop in the middle of a block, a select or a list.
* A real host. This one needs no time to think. With 2 us after each transfer SPI at 15 MHz had 10 to 15 % less, and UART in and I2C nearly the same.

# Before: the first verdict, with UART a3ada6e

Programs `tools/core/uart.py` a3ada6e with flow control, `spi.py` f60050e and `i2c.py` bdb0b42. The bench of this part is the one of commit 27d6d4b. `PAIR` and its tests are gone since then, because the order of two words is gone.

## In short

* One load holds all: 442 of 512 words. All data memory has its place.
* All three work at the same time, and none of them moves an edge of another. SPI and I2C had no failure in any run.
* **The UART with flow control has two faults with the host note as it is.** They have nothing to do with the other two, but a busy port brings them out. Both can be avoided by the host.
* UART in, up to 1 Mbaud, and I2C at 100 and 400 kHz keep 99 to 100 % of the speed that they have alone, at SPI clocks of 1 and 15 MHz. SPI gets what the port of the host has left. At 3 Mbaud the port is too slow, and RTS# holds the far end back.

## First verdict, exactly as it came (seed `letterpress`)

| Part | Result |
|---|---|
| 5 one tape for all, mistakes | 14 of 14, and one test stopped. sigrok **14 of 15** |
| 1, 2 mixed | 8 of 8, **11 of 12** |
| 1, 4 one changes, two go on | 3 of 3, 12 of 12 |
| 1, 3 edges | 42 of 42, **62 of 63** |
| 1, 2 all rates | 9 of 9, 17 of 17, **and two of three tests stopped** |
| 1, 2 limits | 7 of 7, **9 of 11, and three of five tests stopped** |
| 1, 2 a host with 2 us between transfers | 7 of 7, 11 of 11, and one of two tests stopped |

## Errors of the bench, all found after its first run

1. The fault of the I2C judge was caught under another name, so the run with a mistake in I2C stopped.
2. The mistake in SPI turns MISO over too. The bench had asked sigrok to agree with it.
3. The bench stopped when the chip told a lost word. That is a check with a no now, and it is the first fault below.
4. CTS# was judged with `uart_model.obeys`, which asks for more than point 14 of `uart_scope.md`. It is `bench_uart.held` now, as in the bench of the UART.
5. The wait for the first byte had counted as speed.

Entry 4 makes a check weaker, to what the sheet asks. Nothing else is weaker.

## The same with these corrected, and the host as the notes say (seed `letterpress`)

| Part | Result |
|---|---|
| mixed | 8 of 8, 12 of 12 |
| edges, with a still RXD too | 84 of 84, **125 of 126** |
| all rates | **14 of 19, 38 of 43** |
| limits | **9 of 12, 17 of 22** |
| a host with 2 us between transfers | **8 of 9, 16 of 17** |

All failures are of the UART.

## The two faults of the UART

**1. The count of a pair is lost.** The note says: send the address and the count to mailbox 0 in one write. While the last frame of a block is on the wire the sender does not look at its mailbox. The count comes 1.6 us after the address, the box is still full, and the count is lost. The chip tells it in control word 3, bit 1. From there on the sender is out of step and sends wrong words.

* Asked: both words are taken. Came, with a pair 0.3 of a frame after the start of the last frame of 6: lost in 35 of 35 tries, at 115200, 500k, 1M, 2M and 3M baud. In frame 3 of 6: 0 of 35.
* Example at 1 Mbaud: frame 1 from 93637.351 us, the address in the box at 93693.182 us, the count at 93694.782 us.
* It comes with the UART alone. In streams at 1 and 3 Mbaud it came within milliseconds.
* The host can avoid it: write the address, wait until the status says that it is taken, write the count. 0 of 70 lost. This costs speed, because the sender waits for the count.

**2. RTS# goes low while the ring is full.** The note says: write the new limit, then send ffff. It names no time between the two. If the ring comes to the new limit in between, RTS# goes high as it should, and then the late word makes it low. The receiver looks for the one count that equals the limit, so RTS# does not go high again.

* Seen at 3 Mbaud with SPI at 1 MHz and I2C at 400 kHz: limit 1029 written at 5873.12 us, RTS# high at 6411.05, ffff written at 6412.12, RTS# low at 6413.36, and at 6763.6 us 358 words were not read. The ring has 256.
* The host can avoid it: first wait for an empty mailbox, then write the limit and ffff in two transfers with nothing between them. It has not come again with that, with three seeds.

**A no that is not a fault on the wire.** With flow control the sender leaves about 0.26 bit of silence after each frame at 500 kbaud. The judge takes a gap of less than 0.3 bit for none and says "the rate is 486974 baud, 500000 were asked". The edges in the frames are right, and a line may be still for as long as it likes. But it is not "without a gap" either. It also comes at 293888 and 334229 baud.

## With a host that avoids both (`PAIR=two`)

| Part | `letterpress` | `core-2` | `core-3` |
|---|---|---|---|
| 1 one load, no word lost | all hold | all hold | all hold |
| 2 all rates | 43 of 43 | 43 of 43 | 43 of 43 |
| 2 limits | **20 of 22** | **20 of 22** | **20 of 22** |
| 2 slow host | 17 of 17 | 17 of 17 | 17 of 17 |
| 2 mixed | **11 of 12** | 12 of 12 | 12 of 12 |
| 3 edges | **125 of 126** | **124 of 126** | **125 of 126** |
| 4 one changes, two go on | 12 of 12 | **11 of 12** | 12 of 12 |
| 5 one tape, mistakes, sigrok | 16 of 16, 19 of 19 | 16 of 16, 19 of 19 | 16 of 16, 19 of 19 |

These runs had the SPI judge of ad84c3d. With the last one, 399fa1c, which asks for a full quarter of a period on MOSI, the parts mixed, change and tape ran again with all three seeds, and rates and edges with the first. The results are the same.

Each no in 2 and 4 is the rate that is said above. Those in 3 are explained below.

## Measured

**Speed, all three at once** (kB/s on the wires, seed `letterpress`, `PAIR=two`). Alone: UART out 11.5, 91.2 and 215.3, in 11.5, 99.8 and 232.3. SPI 89.1 at 1 MHz and 226.1 at 15 MHz. I2C 10.6 and 40.5. Together the count begins a little later, because all three start in the same moment.

| UART, SPI, I2C | UART out | UART in | RTS# high | SPI | I2C | port busy |
|---|---|---|---|---|---|---|
| 115200, 1 MHz, 100 kHz | 10.8 | 11.5 | 0 % | 81.4 | 10.4 | 49 % |
| 115200, 1 MHz, 400 kHz | 10.7 | 11.5 | 0 % | 74.7 | 39.6 | 63 % |
| 115200, 15 MHz, 100 kHz | 10.5 | 11.5 | 0 % | 202.0 | 10.4 | 89 % |
| 115200, 15 MHz, 400 kHz | 10.3 | 11.5 | 0 % | 176.1 | 39.6 | 91 % |
| 1 Mbaud, 1 MHz, 100 kHz | 85.8 | 99.8 | 0 % | 72.3 | 10.2 | 72 % |
| 1 Mbaud, 1 MHz, 400 kHz | 83.0 | 99.8 | 0 % | 67.8 | 38.5 | 82 % |
| 1 Mbaud, 15 MHz, 100 kHz | 81.2 | 99.8 | 0 % | 149.4 | 10.2 | 96 % |
| 1 Mbaud, 15 MHz, 400 kHz | 80.3 | 99.8 | 0 % | 112.1 | 38.9 | 98 % |
| 3 Mbaud, 1 MHz, 100 kHz | 170.0 | 210.0 | 30 % | 49.2 | 9.9 | 96 % |
| 3 Mbaud, 1 MHz, 400 kHz | 144.0 | 205.5 | 32 % | 37.3 | 34.6 | 97 % |
| 3 Mbaud, 15 MHz, 100 kHz | 144.0 | 182.5 | 40 % | 74.7 | 9.9 | 97 % |
| 3 Mbaud, 15 MHz, 400 kHz | 146.7 | 169.2 | 44 % | 69.4 | 34.6 | 98 % |

* **By the strict rule of the bench all three keep up at no rate that was tried.** The rule was: each needs at most 1 % more time than alone. SPI misses it everywhere, the best is 96 % at the first line. The host has to answer after each block of 32 values, and that answer waits when the port is busy with the others. The clock of a controller may rest, so nothing is lost by it.
* What can not wait is UART in, and it did not have to up to 1 Mbaud. At 2 Mbaud with SPI at 1 MHz and I2C at 400 kHz it had to, RTS# was high for 8 % of the time.
* A word of SPI costs two words of the port each way, whatever its width. The test with one target used 32 bits, the flash 8.

**Edges.** Ten units of each protocol (a block of 24 frames, a select, a list) were sent in six runs with other pauses, four alone and two together. SPI and I2C: no edge moved by a single clock of the chip, at (3 Mbaud, 15 MHz, 400 kHz), (1 Mbaud, 1 MHz, 400 kHz) and (115200, 5 MHz, 100 kHz). The UART: also 0 when RXD is still. When it receives, frames of a block moved by 8, 16 and once 24 clocks. This is the sender itself, which serves the word for RTS# between two frames. It comes alone too, and the port decides when.

**One changes, two go on.** The UART changed format and rate, SPI target, mode, width and clock, I2C between 100 and 400 kHz, five times each, without a load. The other two had one record from the first to the last change, and their judges held.

**Mistakes.** With `broken=True` in one program its own judge refuses, and the other two hold. sigrok refuses each of them too.

## On the gates

`test/gate_level_netlist.v` with Icarus, the host as the notes say: 5 of 5, in 7 minutes. 24 characters out and 40 in at 3 Mbaud, two selects at 15 MHz, 11 events of I2C at 400 kHz, all in 646 us.
