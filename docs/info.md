## How it works

Letterpress is a protocol emulator that stores waveforms, not protocols.

A **letter** is a drawing of two wires over 1 to 16 ticks. Every protocol becomes a small alphabet of letters plus a 16 state spelling table. UART has two letters. 10BASE-T has a falling and a rising edge in the middle of a bit. USB has K, J and SE0. Both the letters and the table are loaded after fabrication.

![The letters of five protocols](alphabets.svg)

The chip has four **voices**. A voice can say letters on its wires with exact timing. It can also hear them: on every tick it compares the last 16 ticks of both wires with all eight letters at once, and reports the nearest letter and the number of wrong ticks. Clock recovery is the same comparison made one tick early and one tick late, so it works for any alphabet.

Four **threads**, one for each voice, run small programs that handle bytes, addresses and answers. They share a 512 word program memory and a 1024 word data memory. CRC, bit stuffing, NRZI, Manchester coding, open drain wires and clock stretching need no code in the thread.

The full description of the instructions and of the 59 configuration words is in [ISA.md](ISA.md).

## How to test

The clock is 60 MHz. The host is the RP2350 of the demo board, over SPI mode 0 at up to 10 MHz, 16 bit words, most significant bit first.

1. Hold `ui[2]` (select) low and write the program to space 0 and the alphabet to space 1. `tools/asm.py` assembles the program, `tools/alphabet.py` turns the drawings into words.
2. Write the start address of the thread to control word 4, 5, 6 or 7.
3. Set the run bit of the thread in control word 0.
4. Exchange words with the program through the mailboxes in space 2.

The chip loses its program when Tiny Tapeout selects another design, because the tile is powered down. Load the program and the alphabet again after each selection, and after a reset.

To see what the chip does before you have one, open [robmbsos.github.io/letterpress/play.html](https://robmbsos.github.io/letterpress/play.html), or `docs/play.html` of the repository, in a browser. It runs the Verilog of this chip.

A first check without any wires: read control word 12. The answer is `4c50` hex.

**What to load first: the UART of `tools/core/uart.py`.** It needs one wire, from P8 out (`uo[2]`) to P8 in (`ui[3]`).

1. Write the two pages that `uart.config(115200)` gives to data words 0 to 127.
2. Load `uart.sender()` in thread 0 with its page at 0, and `uart.receiver()` in thread 1 with its page at 64 and its ring at 256. Set both run bits and wait 50 us.
3. Write the characters to data word 512 and after, each as `uart.frame(value)`. Write the two words of `uart.order(512, count)` to data word 768.
4. Send 768 to the mailbox of thread 0. The answer is the address after the last character.
5. Data word 125 counts what came in. The characters are in the ring from 256 on, and `uart.received(word)` reads them.

[uart_host.md](../tools/core/uart_host.md) has the same steps with code, and the other formats and rates. This was tried in simulation only.

Then one of the others. Each has a note for the host in `tools/core`: SPI controller and target, I2C controller and target, a USB low speed device or host, and a 10BASE-T station, which works in part. UART, SPI and I2C controllers fit together in one load. [CORE.md](CORE.md) says what each one can do and what it can not.

`tools/programs.py` holds small examples for the same five protocols, good to read first. `tools/taught.py` adds CAN, JTAG, SWD, 1-Wire, a PS/2 host, LED strips, a recorder of a wire and eight I2C memories in one program, all written after the first layout, without a change of the Verilog. `tools/more/` adds S/PDIF, HDMI-CEC, MDIO, LIN, NEC infrared, DShot600, MIL-STD-1553B, ARINC 429, DMX512, DALI, Modbus RTU and USB Power Delivery, each with a note of what it leaves out. `tools/drawn/` has programs for ten protocols that a public random number chose, of which five work and five work in part, see [DRAWN.md](DRAWN.md). `test/` runs all of them.

## External hardware

- UART and SPI: none, 3.3 V levels. A pull-up on each select keeps a target quiet while the chip has no program.
- I2C: pull-up resistors on both wires.
- USB low speed: series resistors, and the 1.5 kilohm pull-up on D- when the chip is the device. As the host, 15 kilohm from both wires to ground.
- CAN: a transceiver.
- LIN, DMX512, Modbus, MIL-STD-1553B, ARINC 429 and DALI: the transceiver or bus interface of each. MIL-STD-1553B also needs its transformer.
- HDMI-CEC and MDIO: a pull-up resistor, 27 kilohm to 3.3 V and 1.5 kilohm. S/PDIF: a line driver and a comparator, or the optical parts.
- NEC infrared: a transistor and a LED to send, a demodulator for 38 kHz to receive. DShot600: none.
- USB Power Delivery: a driver and a comparator for the CC wire.
- The ten drawn protocols: see [the list](DRAWN.md#what-a-real-wire-needs).
- 1-Wire and PS/2: pull-up resistors, and a level shifter if the device runs from 5 V.
- 10BASE-T: a line driver, a line receiver and the transformer. The chip gives and takes logic levels. The standard asks for a clock within 100 ppm. The demo board that was measured runs at +92 ppm and others will differ, so for a link to real equipment drive the clock pin from its own 60 MHz oscillator.
