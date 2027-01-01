# Letterpress: a chip that learns a protocol from a drawing

Letterpress is an open source chip for wire protocols, laid out in the IHP 130 nm process, on 8x4 tiles of Tiny Tapeout, for 60 MHz. Four **threads** take turns on one small processor. Each commands a **voice**, a unit that makes and reads signals. No protocol is built in.

We made it for five: UART, SPI, I2C, USB low speed and 10BASE-T Ethernet. Then we froze the Verilog: not one line of it has changed since commit `9ddc23c`. AI models wrote programs for 18 more, among them CAN, JTAG, HDMI-CEC and USB Power Delivery.

The idea is that **the shape of a signal is data.** You draw what a zero and a one look like, and set how fast the drawing runs. The chip says the drawing, and recognises it when it arrives.

All of this is simulation. The chip is not made yet.

![The inside of the chip: host port, two memories, four threads on one datapath, and one of the four voices with its letters, table, matcher, tracking and CRC](inside.svg)

## Try it

[This page](https://robmbsos.github.io/letterpress/play.html) holds the chip, its Verilog compiled for the browser. Draw a zero, a one and a start. The chip says a text in your letters and hears itself. Then damage the wire and see which bytes survive.

One button moves the two most similar letters further apart, and the chip takes the new letters and their limits. We started it from Manchester code with a start letter of our own, and made 5 of 100 ticks wrong. The chip then refused 74 of 3,600 bytes, before 491. But it accepted 3 wrong ones, before none. The search counts ticks and knows nothing about cables, so [this is no better Ethernet](VERIFICATION.md#two-alphabets-on-the-same-bad-wire).

## One bit of Ethernet

Time on the wire is cut into **ticks**, the smallest step of a drawing. A **letter** is a drawing of two wires over 1 to 16 ticks. When a voice listens, it compares the last ticks of both wires with all its letters, on every tick. It reports the nearest one, and how many ticks were wrong.

A bit of 10BASE-T lasts 100 ns, six ticks of one clock each. A 0 is `111000` on one wire and `000111` on the other. A 1 is the opposite. Our receiver compares only the four ticks around the middle of each wire, eight in all, and 0 and 1 differ in every one of them. So three may be wrong, and the nearest letter is still the right one. A wire that stands still agrees with half of either letter, so it is wrong in four. That is over the limit, so the chip knows that the frame has ended.

The receiver of our small example has these commands at its centre, and the complete one differs only in reading 16 bits at a time:

```
hunt 3 1        ; lock on either bit, at most one wrong tick
sync 1 1        ; two ones in a row end the delimiter
read 32 crc     ; data, with the CRC on the way
```

None of them says Manchester. Only the letters do.

The clock of the sender is never quite ours. So the voice also compares one tick early and one tick late, and follows the best of the three.

The table turns bits into letters and back. USB, for example, adds a zero after six ones. So the states of its table count the ones, and the last one says the extra zero, or drops it when it listens.

## The first five

![The letters of the five protocols](alphabets.svg)

The speeds are the highest ones we tested.

| Protocol | Roles | Speed | Words of program | First verdict | Now | Limits |
|---|---|---|---|---|---|---|
| UART | both directions at once | 3 Mbaud | 58 + 79, with flow control 108 + 90 | in part | holds | with flow control above 1.3 Mbaud a pause of one to two bits after each character |
| SPI, 4 modes | controller, target, small flash | 15 MHz, 4 MHz, 500 kHz | 135, 39 to 77, 207 | flash in part | holds | no dual or quad mode |
| I2C | controller, target | 1 MHz, 400 kHz | 120, 67 | one goal in part | holds | mean clock up to 13 % lower |
| USB low speed | device, host | 1.5 Mb/s | 293, 319 | holds | holds | one role at a time, no hubs, no suspend |
| 10BASE-T | station | 10 Mb/s | 495 | in part | in part | 10 ns of moved edges, the standard asks for 13.5. Takes all four threads |

One AI model wrote from each standard what has to hold, and the test. Another one wrote the program. The first verdicts stay public, also the bad ones. [All of them, with the limits](CORE.md).

SPI has four wires and a voice only two. As controller, the voice says clock and data and hears the answer, and the thread moves the select pin. As target, the clock wire makes the ticks and select ends the transfer.

UART, SPI and I2C fit in one load. **Up to 1 Mbaud all three run at the same time and nothing is lost.** SPI then gets what the port of the host has left, about half its speed in the worst case. Above that the port is too slow, and the UART needs flow control.

## The layout

We built this layout here, with the versions that the Tiny Tapeout action uses. The workflow `gds` builds it again from every push. The numbers come from [the metrics of our run](metrics.csv).

![The layout: four voices on the left and in the middle, threads and host port on the right, two memories at the right edge](area.png)

| | |
|---|---|
| Size | 1.72 by 0.71 mm |
| Standard cells, without filler | 49,732 |
| Memories | 512 and 1,024 words of 16 bits |
| Core area in use | 76 %, which is 75 % of the 8x4 slot |
| Setup slack, worst of three corners | 0.453 ns of 16.667 ns |
| Hold slack, worst of three corners | 0.096 ns |
| Routing, LVS and antenna errors | 0 |
| Slew and load warnings, slow corner | 2,262 and 0 |

**It is the second one.** In the first, 13 outputs of the memories had more load than their library allows, up to 115.82 fF where 64 is the limit, so the timing tool had to guess there. After the 18 protocols we repaired it once, with 30 buffers and the same logic. Now no pin is over the limit, and the worst pin of a memory has 40.93 fF.

The slew warnings stay. All of them break a limit of our own, 0.8 ns. The cells allow 2.5, and the slowest edge has 1.87. [More](VERIFICATION.md#slow-edges-and-heavy-loads-in-the-layout).

<!-- SLEW: filled for the repaired layout, from docs/metrics.csv. No run on GitHub has built it yet. When one has, link it here and compare the numbers. -->

The host port has five pins of its own. It loads all 512 words of program in 0.82 ms.

## What came after

The sender for an LED strip has 25 words of program. CAN has 257 and takes two threads, one to listen and one to speak. Most of the 18 speak a part of their standard, and [the limits are listed](VERIFICATION.md).

We chose those 18 ourselves. So we published a list of 36 others, and let chance draw ten of them. The draw came from [drand](https://drand.love), a public source of random numbers, and its number did not exist yet when the list went out. **Five work, and five work only in part.** LPC, the bus of PC boards, needs 33 MHz. We reach 1.5 as host and 1.2 as peripheral. For FlexRay we have frames, not a whole node. This is after one round of corrections, which our rules had not foreseen. [All ten are here](DRAWN.md#the-result).

## Why not PIO or PRU?

The PIO of the RP2040 and the PRU of TI's chips learn new protocols too. The difference is what you write. The official PIO receiver for Manchester code has six instructions, waits for the edge in the middle of a bit, and lets one sample decide.

With us one listener heard all of [256 line codes](SEALED.md) that drand drew. Take the codes 1 and 34. The first writes 0 and 1 as `10` and `01`, the second as `100` and `110`, at another speed. For both the chip runs the same 36 words of program. Of the 59 words of the alphabet 16 differ: letters, speed, limits and CRC. A CRC of another length changes one word, and each further 16 data bits add four.

They are better at other things. PIO runs at 133 MHz and moves 30 pins at once: take it for a fast parallel bus. A PRU is a general processor at 200 MHz. Both have been silicon for years.

## A wire that nobody described

If a shape is data, a computer can also find it. Here the learning is real, and a program on the host does it. The chip records 14,080 samples of a wire, at most one every 33.3 ns. The program works out the letters, the line code and the CRC. The chip gets them and says new frames, and the far end has to accept them.

![One of the wires in four steps: what the chip recorded, the letters that the program found, a new frame of the chip, and three frames that the far end accepted](learning.svg)

Drand drew 256 wires. **For 255 the answer was right.** For the last one the program gave none, and that was right too. On that wire every good frame is still a good frame when all its bits are flipped. Nobody who only listens can know which letter is the zero.

This does not work for any wire. The program knows the family of codes, which we invented, and there was no noise. [The rules and every result](UNKNOWN.md).

## The fault that our own tests had accepted

In CAN, whoever receives a good frame pulls the bus low during one bit, the acknowledge. Our chip did that, and the CAN nodes in our tests accepted it. We had written those nodes ourselves.

Then we gave the recorded pins to [sigrok](https://sigrok.org), free decoders that engineers use with logic analysers. In one frame at 1 Mb/s it saw no acknowledge.

Our chip was late: its pin moved up to 0.62 of a bit after the slot began. Our nodes look at 81 % of the bit and had never noticed. The decoder looks at 70 %, behind a transceiver that adds 0.12 of a bit in our test. So the acknowledge came just after the look. The listening thread has to wake the speaking one, and that takes about 0.3 of a bit.

We moved that signal two instructions earlier. Now the pin moves at 0.50 of a bit at the latest. A sender that looks before 75 %, or a bus with slow transceivers, may still miss it.

## How it was checked

A test shares the blind spots of its author. This table says who judged what.

| What | On the Verilog | On the gates of the layout | Judge |
|---|---|---|---|
| The first five, complete | three seeds | a short part | written by another AI model than the program, and sigrok for all but 10BASE-T |
| Small programs for the first five, and six later protocols | 32 tests | the same 32 | our devices, written from the standards, and a second model of the chip |
| Twelve later protocols | all | most in a shorter test | written by another AI model than the program |
| Ten drawn protocols | all, five only in part | much shorter | the same |
| 256 drawn codes, 256 unknown wires | all | not run | written without knowing the chip |
| 19 of the protocols | 110 of 110 readings | not counted | the decoders of sigrok |

Some things are proved with SymbiYosys and Yices. No thread can change what another one does, or when, except through what they share: the flags, the data memory and the pins. The matcher always reports the nearest letter. A letter lasts exactly its ticks. The memories, the host port and the choice of pins are only tested. [What each check found](VERIFICATION.md#what-each-judge-found).

## What is still open

- **All of this is simulation.** No protocol has run on a real board or with a real device.
- A letter lasts at least two clocks, and a voice has two wires.
- If damage turns one letter into another, the letters alone cannot show it. That needs parity, a CRC or another rule of the protocol.

<!-- FPGA: one paragraph, only if the design has run on a board. Which board and clock, which demos passed, what failed, and that a board says nothing about the speed of the chip. Then correct the first point of the list above. Without a board, delete this comment before publishing. -->

## Who made it

The architecture, the Verilog, the tests and this text were written with AI models, Claude and Codex, under the direction of the author. The Verilog and a second model in Python came from different AI models that shared only the manual.

Everything is in [the repository](../README.md), with the [manual](ISA.md).
