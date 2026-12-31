# Draw three letters, and the chip speaks them

Open [the page](https://robmbsos.github.io/letterpress/play.html) and press **Manchester, as 10BASE-T**. You see a 0, a 1 and a start, drawn on two wires. The page holds our chip, its Verilog compiled for the browser. The chip says "Hello, Jane Street" in these letters, and hears itself.

Now set **Wrong ticks** to 5 of 100. The page turns over random ticks on the wire, and 4 of the 18 bytes are lost. Then press **Look for a stronger alphabet**. The page changes a few ticks at a time and keeps what makes the letters more different. It ends with three letters that nobody designed. The slider still says 5 of 100, and all 18 bytes arrive.

![Two alphabets with 5 of 100 ticks turned over. With the Manchester letters 14 of 18 bytes arrive, with the letters that the page found all 18](stronger.svg)

The chip is the same. It got other drawings, and may now accept three wrong ticks in a letter, not two. This has a price: a 0 and a 1 now differ in 8 ticks, before in 12. In [200 throws of the dice](VERIFICATION.md#two-alphabets-on-the-same-bad-wire) the new letters brought 3,523 of 3,600 bytes through, and Manchester 3,109. But with the new ones the chip accepted 3 wrong bytes, and with Manchester none. Both ends of a real link would have to learn the new letters.

That is the idea of Letterpress: **the shape of a signal is data.**

## One bit of Ethernet

A **letter** is a drawing of two wires over 1 to 16 ticks. The chip has four **voices**, and each one holds eight letters. It says them with exact timing. When it listens, it compares the last 16 ticks of both wires with all eight drawings, on every tick. It reports the nearest one and how many ticks were wrong.

Take a bit of 10BASE-T. It lasts 100 ns, which is six ticks of our 60 MHz clock. A 0 is `111000` on one wire and `000111` on the other. A 1 is the opposite. We compare the four ticks around the middle, on both wires. So eight ticks count, and the two letters differ in all eight. Three of them may be wrong, and the nearest letter is still the right one.

A steady wire is four ticks away from both letters. That is too far, so it is neither, and this is how the chip notices that a frame has ended. The receiver has these three commands at its centre:

```
hunt 3 1        ; lock on either bit, at most one wrong tick
sync 1 1        ; two ones in a row end the delimiter
read 32 crc     ; data, with the check sum on the way
```

None of them says Manchester. Only the drawings do.

The clock of the sender is never quite ours. So the voice also compares one tick early and one tick late, and follows the best of the three. This needs edges in the letters, and no knowledge of the code.

Letters are not yet a protocol. A table of 16 states turns bits into letters and back, and the bit stuffing of USB is only its content. Each voice has a check sum unit for any polynomial up to 32 bits. Four **threads**, one for each voice, run small programs for bytes, addresses and answers. A thread needs four clocks for one instruction, so it never makes an edge that needs exact timing. Four protocols can run at once.

## What came after the layout

We made the chip with five protocols in mind: UART, SPI, I2C, USB low speed and 10BASE-T. Then we froze it, and it learned 18 more, among them CAN, JTAG, HDMI-CEC and USB Power Delivery. Not one gate changed. The sender for an LED strip has 25 words of program, CAN has 257. Most speak a part of their standard, not all of it, and [the limits are listed](VERIFICATION.md).

We chose those 18 ourselves. So we published a list of 36 other protocols, and a public random number that did not exist yet drew ten. **Five work, and five work only in part.** LPC, the bus of PC boards, needs 33 MHz. We reach 1.5 as host and 1.2 as peripheral. For FlexRay we have frames, not a whole node. This is after one round of corrections, which our rules had not foreseen. At the first run it was four, five in part, and LPC did not fit. [All ten are here](DRAWN.md#the-result).

## Why not PIO or PRU?

The PIO of the RP2040 and the PRU of TI's chips learn new protocols too. The difference is what you write. A PIO program says when to look at the wire and what each look means: the official Manchester receiver has six instructions, waits for the edge in the middle of a bit, and lets one sample decide. Differential Manchester is another program, of ten.

With us the program stays, and the drawings and the lengths of the frame change. One listener heard all of [256 line codes](SEALED.md) that a public random number drew. It is longer than the PIO programs, 36 to 48 words. It also finds the start and the end of a frame and checks its sum, which they do not.

They are better at other things. PIO runs at 133 MHz and moves 30 pins at once. Our chip runs at 60 MHz, and a voice has two wires. For a fast parallel bus, take PIO. A PRU is a general processor at 200 MHz that reaches the whole chip around it. Both have been silicon for years. Ours is a layout and a simulation.

## A wire that nobody described

If a shape is data, a computer can also find it. The chip records a wire that nobody described. A program on the host works out the letters, the code and the check sum. The chip gets them as an alphabet, says new frames, and the far end has to accept them. Nobody writes a new program for the chip.

A public random number drew 256 wires. **The chip and its host learned 255.** For the last one they gave no answer, and that was right. On that wire every good frame is still a good frame when all its bits are turned over. Nobody who only listens can know which letter is the zero.

This does not work for any wire. The program knows the family of codes, which we invented, and there was no noise. [The rules and every result](UNKNOWN.md).

## The fault that our own tests had accepted

In CAN, whoever receives a good frame pulls the bus low during one bit, the acknowledge. Our chip did that, and the CAN nodes in our tests accepted it. We had written those nodes ourselves, from the standard.

Then we gave the recorded pins to [sigrok](https://sigrok.org), the free decoders that engineers use with logic analysers. In one frame at 1 Mb/s it saw no acknowledge.

Our chip was late: its pin moved up to 0.62 of a bit after the slot began. Our own nodes look at 81 % of the bit and had never noticed. The decoder looks at 70 % if you do not change it, and it reads the wire behind the transceiver. In our test that adds 60 ns each way, 0.12 of a bit, so the acknowledge came just after the look. The thread that listens has to wake the thread that speaks, and that takes about 18 clocks, 0.3 of a bit.

We moved that signal two instructions earlier. Now the pin moves at 0.50 of a bit at the latest. That is better, not perfect. A sender that looks before 75 % of a bit, or a bus with slow transceivers, may still miss it.

A test shares the blind spots of its author. So for 12 of our 18 later protocols, and for the ten drawn ones, one AI model wrote the judge from the standard, and another one wrote the program after that. Sigrok now reads 19 of our protocols. And one thing is proved for every program, not tested: no thread can change what another thread does, or when, unless they share data on purpose. [What each check found](VERIFICATION.md#what-each-judge-found).

## What is still open

- **All of this is simulation.** No protocol has run on a real board or with a real device.
- The rounds of random codes ran on the Verilog. On the gates of the layout, most later protocols had a shorter test.
- A letter has at most two wires and 16 ticks, and lasts at least two clocks. The chip has 14 outputs and 13 inputs, and 8 of them share a pin.
- If damage turns one letter into another, only a check sum can find it. Without one, the chip reports a good byte.

<!-- FPGA: one paragraph, only if the design has run on a board. Which board and clock, which demos passed, what failed, and that a board says nothing about the speed of the chip. Then correct the first point of the list above. -->

## Who made it

The architecture, the Verilog, the tests and this text were written with AI models, Claude and Codex, under the direction of the author. The Verilog and a golden model in Python came from different AI models that shared only the manual. Where the two disagreed, the manual was made clearer first, then the wrong side was fixed.

Everything is in [the repository](../README.md), with the [manual](ISA.md). With Docker, `tools/unknown.sh "any words" 2` lets the chip learn two wires that your own words draw.
