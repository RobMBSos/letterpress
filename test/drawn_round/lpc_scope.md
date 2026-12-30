# Scope: `lpc`, the Low Pin Count bus of PC boards

Sources: Intel LPC Interface Specification 1.1 (251289-001, pages below). It takes its signal timing from the PCI specification (10.1), which is not public: the numbers here are tables 16 and 18 of the data sheet SST49LF080A (S71235), an LPC flash.

- **Roles.** Host and peripheral. Peripherals may ask for DMA or become bus master.
- **Wires** (tables 1, 2). `LCLK` into both, from the board. `LFRAME#` from the host. `LAD[3:0]` both ways, with pull-ups. `LRESET#` into both. Optional: `LDRQ#`, `SERIRQ`, `CLKRUN#`, `LPME#`, `LPCPD#`, `LSMI#`.
- **Clock.** 33 MHz, the PCI clock (table 1). Period at least 30 ns, high and low at least 11 ns each.
- **Data.** Taken at the rising edge: 7 ns before it and 0 ns after it. An output changes 2 to 11 ns after the rising edge, drives not before 2 ns, and is off after 28 ns at the latest.
- **Cycles.** A nibble for each clock:
  - Start: `LFRAME#` low for one clock or more, the last nibble counts, `0000`. Then type and direction: `0000` I/O read, `0010` I/O write, `0100` memory read, `0110` memory write (p. 15; bit 0 is ignored).
  - Address: 4 nibbles for I/O, 8 for memory, high nibble first. A data byte is 2 nibbles, **low** nibble first (p. 16).
  - Read: address, turn-around, SYNC, data, turn-around. Write: address, **data, turn-around, SYNC**, turn-around (tables 6, 7, 9, 10).
  - Turn-around (p. 16): `1111` is driven for one clock, then nobody drives for one clock.
  - SYNC (p. 17), from the peripheral: `0000` ready, `1010` error, before it any number of `0101` (short, at most 8) or `0110` (long), not mixed. No SYNC for 3 clocks: the host may stop.
  - Abort (p. 20): `LFRAME#` low for at least 4 clocks, `1111` in the 4th at the latest.
  - Firmware memory (p. 21-24): start `1101` or `1110`, IDSEL, 7 nibbles of address, size, data of 1 byte, optional 2, 4, 16, 128.
  - DMA (chapter 6) and bus master (chapter 7), both asked for on `LDRQ#`.
- **What the decoder reads, tried with signals made from the tables.** Of a memory or I/O **read** without wait states it gives type, address, SYNC and data, but only if `LFRAME#` rises while the clock is high and `LAD` changes when the clock falls or later. At 33 MHz that is one corner: clock high for 11 ns and `LAD` 11 ns after the edge.
- **Faults of the decoder.** (a) It takes any change of a pin while the clock is high as one more clock. With `LAD` 6 ns after the edge it reads each nibble twice: `0x12345678` becomes `0x11223344`. (b) With no such change it is one nibble late. (c) It reads a write in the order of a read. (d) It knows one clock of SYNC only. (e) DMA, bus master and firmware cycles are not read. **By the last rule of DRAWN.md `lpc` is at best "works in part".** The signals are in the self-check.
- **Outside of the chip.** The pull-ups (15k to 100k on `LAD`), drive strength for PCI, the clock of the board.

## Works means

1. At `LCLK` of 33 MHz, as host and as peripheral, all four target cycles, with 0 to 8 short and more long wait states, `1010`, abort, and no SYNC at all, with random addresses and data. The model of the other side agrees, and no two drive `LAD` at once.
2. Also firmware memory cycles, DMA in 8 and 16 bits with `LDRQ#`, and bus master cycles.
3. The decoder reads all of it. It cannot, see above. The result cannot be a full one, so no model is written for DMA and bus master: a program that speaks them says so, but they are not judged.

## Works in part means

One role with at least one of the four target cycles, complete with its turn-arounds and wait states, accepted by the model of the other side, and the decoder reads what it can read: reads without wait states. The clock may be slower than 33 MHz and must be named, with the limit that the chip has. All other times (2 to 11 ns, 7 ns, 28 ns) are judged as they stand. If one of them cannot be met, it is named with its number, and whether the rest still counts is the decision of the coordinator. Less than this is "does not fit".
