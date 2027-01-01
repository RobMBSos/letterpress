# The five main protocols, as complete programs

The chip was made for UART, SPI, I2C, USB low speed and 10BASE-T. The first programs for them were small examples, each for one role and one case. These are programs for real use: more formats, both directions, errors, limits, and a note for the person who writes the host.

No line of Verilog changed for them, it is that of commit `9ddc23c`. **All of this is simulation.** No program has run on a real chip or with a real device.

## In short

| Protocol | Roles | Tested up to | Words of program | First verdict | Corrections | Now |
|---|---|---|---|---|---|---|
| [UART](#uart) | both directions at once | 3 Mbaud | 58 + 79, with flow control 108 + 90 | works in part | 2 | all points hold, one in part with flow control above 1.3 Mbaud |
| [SPI](#spi) | controller, target, small flash memory | 15 MHz, 4 MHz, 500 kHz | 135, 39 to 77, 207 | controller and target work, memory in part | 1 | all points hold |
| [I2C](#i2c) | controller, target | 1 MHz, 400 kHz | 120, 67 | works, one goal in part | 1 | all points hold |
| [USB low speed](#usb-low-speed) | device, host | 1.5 Mb/s | 293, 319 | all points hold, after corrections of the bench | 0 | all points hold |
| [10BASE-T](#10base-t) | station, both directions | 10 Mb/s | 495 | works in part | 4, the second one was rejected | works in part: 3 of 16 points hold in part. Moved edges of 10 ns, and the standard asks for 13.5 |

The words do not include the loader, 7 words that all programs on one chip share. The chip has 512.

## The rule of the round

Two AI models shared the work, GPT-6.3 Astra and Claude Opus 5.6.

1. First a sheet from the standard says what "works" means, point by point. Then comes a model of the far end. Both existed before the program.
2. The other AI model writes the program and a note for the host. It gets the sheet.
3. The author of the sheet writes the test bench, and uses the program only as the note says. For 10BASE-T this author saw the first 53 lines of the program by mistake, and says so in the verdict. The bench is committed before its first run.
4. The first verdict stays as it came. Errors of the bench are named beside it. The benches of UART, SPI, I2C and USB all had some in their first run.
5. The author of the program corrects it after that, and the bench judges again. Each correction is counted.

| Protocol | Sheet, model and bench | Program | Everything about it |
|---|---|---|---|
| UART | Opus | Astra | [sheet](../test/core_round/uart_scope.md), [verdicts](../test/core_round/uart_verdict.md), [host note](../tools/core/uart_host.md) |
| SPI | Opus | Astra | [sheet](../test/core_round/spi_scope.md), [verdicts](../test/core_round/spi_verdict.md), [host note](../tools/core/spi_host.md) |
| I2C | Astra | Opus | [sheet](../test/core_round/i2c_scope.md), [verdicts](../test/core_round/i2c_results.md), [host note](../tools/core/i2c_host.md) |
| USB low speed | Astra | Opus | [sheet](../test/core_round/usb_scope.md), [verdicts](../test/core_round/usb_results.md), [host note](../tools/core/usb_host.md) |
| 10BASE-T | Opus | Astra | [sheet](../test/core_round/tenbase_scope.md), [verdicts](../test/core_round/tenbase_verdict.md), [host note](../tools/core/tenbase_host.md) |

The benches ran with three seeds on the Verilog. A short part of each ran on the gates of the layout. The decoders of sigrok read the pins too, but for 10BASE-T they have none.

## UART

Sends and receives at the same time, each in its own thread. 5 to 9 data bits, five kinds of parity, 1, 1.5 or 2 stop bits: all 75 formats. Any rate from 300 baud to 3 Mbaud. It sends breaks and tells parity errors, framing errors and breaks. Flow control with RTS# and CTS# is a second version of the same program.

* **First verdict: works in part.** At 2.5 to 2.95 Mbaud some bytes were wrong when the far end was at the fast end of its tolerance. At 3 Mbaud a byte directly after a short break was wrong. RTS# did not go low while CTS# stopped the sender.
* **Correction 1** repaired these three. All points held.
* The test of three protocols at once then found two faults in flow control: an order of two words could lose its second word, and RTS# could go low while the ring was full.
* **Correction 2** repairs both, with one word for each order. Every point holds with three seeds and on the gates, but one: with flow control above 1.3 Mbaud point 6 is in part. The sheet allows less than one bit of silence between two frames, and at 3 Mbaud it is two. No byte is wrong or lost there, the sender is only slower than the wire.

Limits: with flow control the sender leaves about 0.65 us of silence after a frame. The host has to read the ring of 256 characters in time. Line drivers for RS-232 or RS-485 are outside.

## SPI

**Controller:** all four modes, words of 4 to 32 bits, both bit orders, three selects, 1 kHz to 15 MHz. Transfers of any length, tried with 5,000 bytes.

**Target:** all four modes at up to 4 MHz, or 1.25 MHz if the answer has to follow the command at once. Five versions: receive, stream, command, delayed and packed. The sizes in the table include 9 words that take MISO off the wire.

**Small flash memory:** 512 bytes, with the main commands of a W25Q, at 500 kHz.

* **First verdict:** controller and target work, but for one clock where MOSI was 3 ns short of a quarter of a period. The memory works in part: the identity 90h was wrong when it was read on, and the status did not show WEL during the work.
* **Correction 1:** 1703 of 1703 checks with each of three seeds.

Limits: in modes 1 and 3 the target has no room above 4 MHz. The clock of the controller rests between words. A real W25Q runs at 50 MHz, this small memory at 500 kHz. No dual or quad mode.

## I2C

**Controller:** reads and writes of any length, repeated START, ten bit addresses, clock stretching, at 100 kHz, 400 kHz and 1 MHz. It gives way to a second controller and tells it. It reports a wire that is stuck.

**Target:** up to 256 registers at any address, at 100 and 400 kHz.

* **First verdict:** points 1 to 6 hold. Point 7 in part: when two controllers read the same target, the chip did not see that it had lost in the last acknowledge.
* **Correction 1:** points 1 to 7 hold. 102 of 102 tests in nine runs, and the 9 that had failed hold too. sigrok agrees on 2,205 transfers.

Limits: the mean clock is lower than the one asked, 378 kHz for 400 and 872 for 1000. The target is not for 1 MHz. Two controllers at once have some cases that the standard forbids or leaves open, see the host note. No high-speed mode.

## USB low speed

**Device:** control transfers on endpoint 0 and one interrupt endpoint. The chip answers each packet by itself in time, and the host processor has the time of the standard for its part. The example is a mouse.

**Host:** reset, keep-alive, control transfers and polls for one device that is connected directly. It repeats lost packets.

* **First verdict:** all eight points of the sheet hold, without a correction of the program. Before that, in the first run of the bench, 4 tests passed and 10 failed with each seed. The bench had errors, among them no reset before the first request. They are named in the results.
* One claim of the host note was wrong: it gave a margin of 5 % for the clock of the other side. Measured are 2.5 %. The standard asks for 1.5 % of a device and 0.05 % of a host. The note says it now.

Limits: one role at a time on a chip. No hubs, no suspend and resume, no full speed, one interrupt endpoint. Pull-ups, resistors and the shape of the edges are outside.

## 10BASE-T

A station on a twisted pair. It sends and receives frames, pads short ones, adds and checks the check sequence, and filters by address. It sends link pulses and tells the state of the link. In half duplex it waits for silence, notices collisions and tries again. Full duplex is another setting. It needs all four threads, and with the loader 502 of the 512 words.

* **First verdict: works in part**, 39 of 42 tests. A frame was lost when its edges were moved by up to 13.5 ns. After a collision near the end of a frame the host heard success, and no new try came.
* **Correction 1** was for the late collisions. The host was told of each one that the bench made. No damaged frame was told as good, in 3,570 tries. The bench then found a limit that no point of the sheet has: a packet that waits could be overwritten by frames for other stations.
* **Correction 2: rejected.** It protects a waiting packet, and the chip stops sooner after a collision. But with moved or missing edges the receiver could stop for good, with two of three seeds.
* **Correction 3** was for that, and the receiver goes on now, whatever was on the wire. The verdict was written. Then the session that coordinated the round repeated the whole bench with another seed, and one test failed. A signal of 3.2 us had met the start of a frame, and the host heard success. Three seeds had not shown it. So the bench got a new test for short signals, and this version failed in every part of it.
* **Correction 4** is for these signals. In the new test none of the 8,407 frames that were hit was told as a success. The repeat with a fourth seed found only the limits below.

**Three points of 16 hold in part:**

* **Point 5, moved edges: the standard is not met.** It asks that edges may move by 13.5 ns. Then the chip loses 19 to 39 of 1,000 frames at one end of the allowed clocks, and 70 to 93 at the other. With 11 ns it lost 1 of 6,000, and with 10 ns none of 6,000.
* **Point 6, a frame cut in its last bit.** The sheet asks that it is refused. The chip tells it as good when half of that bit has come. The bytes are right.
* **Point 13, collisions.** A hit in the last 0.87 us of a frame is told to the host, but the chip does not send the frame again.

Noise of less than 1 us just before a frame begins can cost one more try. No frame was lost by it.

Limits: the memory has room for 800 words of frames, both directions together, so two frames of full length do not fit at the same time. The host sets how the room is divided. The line driver, the receiver, the transformer and a clock within 100 ppm are outside. There is no negotiation of the speed.

## Three at the same time

UART, SPI controller and I2C controller fit into one load: 460 of 512 words, or 399 if the UART has no flow control. Each has pins and data memory of its own. The host note for all three is [together_host.md](../test/core_round/together_host.md).

**Up to 1 Mbaud all three run at the same time and nothing is lost.** UART in both directions and I2C at 100 or 400 kHz keep 100 % of the speed that they have alone. SPI gets what is left of the 10 MHz port of the host: 97 % of its speed in the easiest case, about half in the hardest. No edge of SPI or I2C moves by a single clock because of the others.

What does not hold:

* From 2 Mbaud on the port of the host is too slow for all three. Use flow control there. Without it the chip lost received bytes at 3 Mbaud.
* With flow control the frames of a block can start up to 1.3 us later, because the sender serves its own RTS# between them.
* The strict rule of the bench was at most 1 % more time than alone, for each of the three. SPI misses it at every rate.
* In two of 15 changes of format and rate the judge of the UART could not prove the rate to 1 %. The bits that it saw were right.

A separate session of Claude Opus 5.6, which had written none of the programs, made this test. The judges are those of the three benches. [All verdicts, also the first one](../test/core_round/together_verdict.md).

The other programs need more room. 10BASE-T takes all four threads. A USB role takes two threads and about 300 words. Other sets than the one above were not tried.

## Run it

```sh
test/core_round/bench.sh uart                          # also spi and tenbase. SEED="any words" for other contents
I2C_KHZ=400 test/core_round/bench_i2c.sh               # also 100 and 1000. CORE_SEED=core-2
FILTER='enumerate|control|out|damage|wait|rates|edges|setup' test/core_round/bench_usb.sh
test/core_round/bench_together.sh                      # three at once
```

The scripts for I2C and USB also let sigrok read the pins. The first one does it with `TAPES=yes` in front, and the last one does it in its part `tape`. 10BASE-T has no decoder. `core.yaml` runs them on GitHub, on the Verilog with one seed.

**What is not in that job.** A green `core.yaml` says nothing about these:

| Left out | Why | Command |
|---|---|---|
| UART: silence between characters with flow control at 3 Mbaud | Fails as documented: 2 bits, less than 1 is asked | `test/core_round/bench.sh uart 'uart_starts/flow=True.*'` |
| UART: long wires at 300 and 1200 baud, and more than 65536 bytes | Takes too long. All 6 checks held, with one seed | `LONG=yes test/core_round/bench.sh uart 'uart_long.*'` |
| USB: the old claim of 5 % for the clock of the other side, in both roles | Fails as documented: 2.5 % was measured | `FILTER=claim test/core_round/bench_usb.sh` |
| Three at once: edges of the UART with flow control, and without it at 3 Mbaud | Fails as documented: frames start up to 80 clocks later, and received bytes are lost | `test/core_round/bench_together.sh edges` runs all edges |
| 10BASE-T: edges moved by 13.5 ns | Fails as documented, point 5. 11 to 13 ns are only measured | `test/core_round/bench.sh tenbase 'tenbase_thousand.*'`, about an hour, and `'tenbase_heard.*'` |
| 10BASE-T: a frame cut in its last bit | Fails as documented, point 6: it is told as good | `test/core_round/bench.sh tenbase 'tenbase_lastbit/where=last.*'` |
| 10BASE-T: a new try after a hit near the end of a frame | Fails as documented, point 13 | `test/core_round/bench.sh tenbase 'tenbase_hits.*'` |
| The programs with a mistake on purpose | They have to fail. Only the three at once have theirs in the job, in the part `tape` | `WRONG=yes test/core_round/bench.sh uart`, also `spi` and `tenbase`. `BROKEN=yes` before `bench_i2c.sh` and `bench_usb.sh`, which then end with an error |
| I2C: another controller holds SDA low, or goes on with a zero, where ours wants a STOP or a repeated START | A promise of the host note that goes beyond the standard, with a script of its own. It held | `test/core_round/bench_i2c_boundary.sh`, also with `WINNER=yes` |
| USB: how far the clock of the other side may be off | Only measures | `MARGINS=yes test/core_round/bench_usb.sh` |
| The short runs on the gates | They need the netlist of a layout. `gates.yaml` runs them after each layout | `GATES=yes test/core_round/bench.sh uart 'uart_gates.*'`, also `spi` and `tenbase`. `GATES=yes` before `bench_i2c.sh` and `bench_usb.sh`. `bench_together.sh gates` |
| The other two seeds | Take too long | `SEED=core-2` or `core-3`. For I2C and USB it is `CORE_SEED` |

The reasons are in the verdict of each protocol. The quick tests that the authors of the programs made for themselves (`own_*.py`) are not in the job either. They are no judges.
