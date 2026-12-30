# Scope: `avr_pdi`, the Program and Debug Interface of AVR XMEGA

Sources: Atmel XMEGA AU manual 8331F, chapter 32 (pages below), application note AVR1612, data sheet of ATxmega128A4U (table 36-18). The decoder names the first two itself.

- **Roles.** A programmer and a target. The programmer makes the clock and begins everything.
- **Wires.** `PDI_CLK`, which is the reset pin, from the programmer. `PDI_DATA` both ways, half duplex.
- **Speed.** At least about 10 kHz: a slower clock switches the interface off (32.3.2). The sources name no highest speed.
- **Bits.** Data change at the falling edge and are taken at the rising edge (32.3.4). The model asks that data do not change while the clock is high, and gives no other time, because the sources have none.
- **Frame** (32.3.3). Start 0, 8 bits, low bit first, even parity, two stop bits 1. Idle bits 1 may stand between frames. BREAK is 12 bits of 0 or more.
- **Enable** (32.3.1). Data high for longer than the reset pulse (1000 ns at most), then 16 clocks with data high, the first within 100 us.
- **Change of direction** (32.3.7). The target waits 2 idle bits and its guard time, 128 bits after enable, or 64 to 2 as set in `CTRL`. The model counts the guard time as the whole wait, 2 at least. After an answer the programmer leaves 1 idle bit or more.
- **Instructions** (32.5.6, figure 32-14). `LDS`, `STS` with address and data of 1 to 4 bytes. `LD`, `ST` over `*(ptr)`, `*(ptr++)`, or `ptr` itself. `LDCS`, `STCS` for STATUS, RESET, CTRL. `REPEAT` with a count of 1 to 4 bytes: the next instruction runs count + 1 times. The manual does not say whether an address comes again, so the model takes `REPEAT` only before `LD` and `ST`. `KEY` with 8 bytes. Low byte first.
- **Faults on the line** (32.3.6, 32.3.8, 32.5.4). Wrong parity, a stop bit of 0 or a collision puts the target into its error state, until a BREAK. Two BREAK, with a 1 between them, always bring it back.
- **What the decoder reads.** All instructions with their addresses and data, for both directions, the parity and the first stop bit. It does not look at the second stop bit, the enable sequence, the guard time or collisions. A frame with a wrong parity is marked and left out.
- **Fault of the decoder.** At the end of a BREAK it compares a number with a text and stops with `TypeError: argument 2 must be int, not None`. Nothing after a BREAK is read. **By the last rule of DRAWN.md `avr_pdi` is at best "works in part".** The signal is in the self-check.
- **Outside of the chip.** Level shifting, the pull resistor and bus keeper of the data pin. The other physical layer, JTAG, is not what this decoder reads.

## Works means

1. Programmer: enable, then all eight instructions with all sizes and pointer modes, random addresses and data, `REPEAT` with several counts, as one session. The model of the target obeys without an error, its memory is right, and the host of the chip gets what the target answered. The decoder reads the same instructions and data, no more.
2. Programmer: guard times of 128, 2 and one between them, and pauses of the target longer than that. BREAK, two BREAK, and work after them. A wrong parity or stop bit from the target is reported to the host.
3. Target: the model of a programmer enables it, reads and writes a small memory with the same instructions, and gets every answer after the guard time that it set. A frame with a fault and a BREAK are handled as in 32.5.4. The clock may stand still for 50 us and may not be faster than the chip says.
4. No side drives the data wire against the other. The clock is 10 kHz or more all the time, and its speed is stated.

## Works in part means

One role with its first point (1 or 3) complete for a stated set of instructions, or all points without the decoder at a BREAK. What is missing is named: a role, instructions, sizes, BREAK, the check of faults.
