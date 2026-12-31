# Letterpress: a chip that learns a protocol from a drawing

Letterpress is an open source chip that speaks wire protocols. It is laid out in the IHP 130 nm process, on 8x4 tiles of Tiny Tapeout, for 60 MHz. Inside are four small processors, the **threads**, four signal engines, the **voices**, and two memories. No protocol is built in.

We made it for five: UART, SPI, I2C, USB low speed and 10BASE-T Ethernet. Then we froze it, and it learned 18 more, among them CAN, JTAG, HDMI-CEC and USB Power Delivery. Not one gate changed.

One idea makes this possible: **the shape of a signal is data.** You do not program when to look at a wire. You draw what a zero and a one look like. The chip says it, and finds it again in what arrives.

All of this is simulation. The chip is not made yet.

## Try it

[This page](https://robmbsos.github.io/letterpress/play.html) holds the chip, its Verilog compiled for the browser. Draw a zero, a one and a start. The chip says a text in your letters and hears itself. Then damage the wire and see which bytes survive.

The button **Look for a stronger alphabet** moves the two most similar letters further apart, and the chip takes the result as it is. The search counts ticks and nothing else, so its letters are [no better code for a real cable](VERIFICATION.md#two-alphabets-on-the-same-bad-wire).

## One bit of Ethernet

Time on the wire is cut into **ticks**, the smallest step of a drawing. A **letter** is a drawing of two wires over 1 to 16 ticks. Each voice holds eight. When it listens, it compares the last ticks of both wires with all its letters, on every tick. It reports the nearest one, and how many ticks were wrong.

A bit of 10BASE-T lasts 100 ns, six ticks of one clock each. A 0 is `111000` on one wire and `000111` on the other. A 1 is the opposite. Our receiver compares only the four ticks around the middle. On two wires that makes eight, and 0 and 1 differ in all of them. Three may be wrong, and the nearest letter is still the right one. A steady wire is four away from both. That is too far, so the chip knows that the frame has ended.

The receiver has these commands at its centre:

```
hunt 3 1        ; lock on either bit, at most one wrong tick
sync 1 1        ; two ones in a row end the delimiter
read 32 crc     ; data, with the CRC on the way
```

None of them says Manchester. Only the letters do.

The clock of the sender is never quite ours. So the voice also compares one tick early and one tick late, and follows the best of the three. A table of 16 states turns bits into letters and back. The bit stuffing of USB is only its content. Each voice has a CRC unit for any polynomial up to 32 bits.

The voice makes every edge that needs exact timing, because a thread needs four clocks for one instruction. The threads do the rest: bytes, addresses, answers.

## The first five

![The letters of the five protocols, as they are loaded into the chip](alphabets.svg)

Each role takes one thread and one voice. The speeds are the ones we tested.

| Protocol | Roles | Speed | Words of program | Not in these programs |
|---|---|---|---|---|
| UART | send, receive | 115,200 baud | 16, 19 | parity, other lengths than 8 bits |
| SPI, 4 modes | controller, target | 2.5 MHz, target up to 4 MHz | 26, 26 or 27 | other lengths than 32 bits |
| I2C | controller, target | 400 kHz | 37, 48 | writing, a second controller |
| USB low speed | host, device | 1.5 Mb/s | 65, 75 | everything but one IN transaction |
| 10BASE-T | send, receive | 10 Mb/s | 35, 55 | link pulses, collisions |

SPI has four wires and a voice only two. As controller, the voice says clock and data and hears the answer, and the thread moves the select pin. As target, the clock wire makes the ticks and select ends the transfer.

The test `four_protocols` runs all but SPI at once, between two chips with different clocks. It also passes on the gates of the layout, and so do the SPI tests.

## The layout

These numbers come from [the run on GitHub](https://github.com/RobMBSos/letterpress/actions/runs/52940983451) that built it.

![The layout: four voices on the left and in the middle, threads and host port on the right, two memories at the right edge](area.png)

| | |
|---|---|
| Size | 1.72 by 0.71 mm |
| Standard cells, without filler | 49,694 |
| Memories | 512 and 1,024 words of 16 bits |
| Core area in use | 76 % |
| Setup slack, worst of three corners | 0.487 ns of 16.667 ns |
| Hold slack, worst of three corners | 0.059 ns |
| Routing, LVS and antenna errors | 0 |
| Slew and load warnings, slow corner | 2,199 and 12 |

The last row is open. In the other two corners there are 128 and 0 slew warnings, and 13 load warnings in each.

<!-- SLEW: one or two sentences on what these warnings mean, when the other agent has the answer. Until then this place stays open. The same file also counts 116 marks in the power grid (74 VPWR, 42 VGND) and 52 overlaps in Magic. -->

The host loads the chip through SPI at up to 10 MHz. All 512 words of program take 0.82 ms. This port uses five pins. The protocols have 14 outputs and 13 inputs, and 8 of them share a pin.

## What came after

The sender for an LED strip has 25 words of program. CAN has 257 and takes two threads, one to listen and one to speak. Most of the 18 speak a part of their standard, and [the limits are listed](VERIFICATION.md).

We chose those 18 ourselves. So we published a list of 36 other protocols, and a public random number that did not exist yet, from the [drand](https://drand.love) beacon, drew ten. **Five work, and five work only in part.** LPC, the bus of PC boards, needs 33 MHz. We reach 1.5 as host and 1.2 as peripheral. For FlexRay we have frames, not a whole node. This is after one round of corrections, which our rules had not foreseen. [All ten are here](DRAWN.md#the-result).

## Why not PIO or PRU?

The PIO of the RP2040 and the PRU of TI's chips learn new protocols too. The difference is what you write. The official PIO receiver for Manchester code has six instructions, waits for the edge in the middle of a bit, and lets one sample decide. Differential Manchester is another program, of ten.

With us the program stays, and the letters change. One listener heard all of [256 line codes](SEALED.md) that drand drew. It has 36 words for frames of 16 data bits, and four more for each further 16, because it is written out word by word. It also finds the start and the end of a frame and checks the CRC, which the PIO programs do not.

They are better at other things. PIO runs at 133 MHz and moves 30 pins at once. For a fast parallel bus, take PIO. A PRU is a general processor at 200 MHz that reaches the whole chip around it. Both have been silicon for years.

## A wire that nobody described

If a shape is data, a computer can also find it. The chip only records and speaks: it keeps 14,080 samples of a wire, at most one every 33.3 ns. A program on the host works out the letters, the line code and the CRC. The chip gets them, says new frames, and the far end has to accept them.

![One of the wires in four steps: what the chip recorded, the letters that the program found, a new frame of the chip, and three frames that the far end accepted](learning.svg)

Drand drew 256 wires. **For 255 the answer was right.** For the last one the program gave none, and that was right too. On that wire every good frame is still a good frame when all its bits are flipped. Nobody who only listens can know which letter is the zero.

This does not work for any wire. The program knows the family of codes, which we invented, and there was no noise. [The rules and every result](UNKNOWN.md).

## The fault that our own tests had accepted

In CAN, whoever receives a good frame pulls the bus low during one bit, the acknowledge. Our chip did that, and the CAN nodes in our tests accepted it. We had written those nodes ourselves, from the standard.

Then we gave the recorded pins to [sigrok](https://sigrok.org), the free decoders that engineers use with logic analysers. In one frame at 1 Mb/s it saw no acknowledge.

Our chip was late: its pin moved up to 0.62 of a bit after the slot began. Our own nodes look at 81 % of the bit and had never noticed. The decoder looks at 70 %, behind a transceiver that adds 0.12 of a bit in our test. So the acknowledge came just after the look. The thread that listens has to wake the thread that speaks, and that takes about 0.3 of a bit.

We moved that signal two instructions earlier. Now the pin moves at 0.50 of a bit at the latest. A sender that looks before 75 %, or a bus with slow transceivers, may still miss it.

## How it was checked

A test shares the blind spots of its author. So for 12 of the 18 later protocols, and for the ten drawn ones, one AI model wrote the judge from the standard, and another one the program. Sigrok now reads 19 of our protocols.

Some things are proved for every case, with SymbiYosys and Yices. No thread can change what another one does, or when, unless they share data on purpose. The matcher always reports the nearest letter. A letter lasts exactly its ticks. The memories, the host port and the choice of pins are only tested. [What each check found](VERIFICATION.md#what-each-judge-found).

## What is still open

- **All of this is simulation.** No protocol has run on a real board or with a real device.
- On the gates of the layout, most later protocols had a shorter test.
- A letter lasts at least two clocks, and a voice has two wires.
- If damage turns one letter into another, only a CRC can find it.

<!-- FPGA: one paragraph, only if the design has run on a board. Which board and clock, which demos passed, what failed, and that a board says nothing about the speed of the chip. Then correct the first point of the list above. Without a board, delete this comment before publishing. -->

## Who made it

The architecture, the Verilog, the tests and this text were written with AI models, Claude and Codex, under the direction of the author. The Verilog and a golden model in Python came from different AI models that shared only the manual. Where the two disagreed, the manual was made clearer first, then the wrong side was fixed.

Everything is in [the repository](../README.md), with the [manual](ISA.md).
