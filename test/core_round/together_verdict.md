# Verdict: UART, SPI controller and I2C controller at once

Programs `tools/core/uart.py` a3ada6e with flow control, `spi.py` f60050e and `i2c.py` bdb0b42. Bench `bench_together.py`, with the plan of `together_host.md`. The judges are those of the three benches, unchanged. All times are simulated, the clock of the chip is 59.995 MHz. The host has a 10 MHz port and starts the next transfer at once.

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

## Not done

* UART without flow control (55 and 79 words). Then the sender has no silence between frames.
* I2C at 1 MHz, a second controller on the bus and a target that stretches, while the others work. SPI and I2C as targets next to the others.
* A stop in the middle of a block, a select or a list.
* A real host. This one needs no time to think. With 2 us after each transfer SPI at 15 MHz had 10 to 15 % less, and UART in and I2C nearly the same.
