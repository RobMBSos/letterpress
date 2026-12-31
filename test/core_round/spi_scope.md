# Scope: SPI, controller and target, with a W25Q flash as proof

There is no standard for the bus. Sources: Motorola SPI Block Guide V02.07 (S12SPIV2/D), clauses below as "BG". Winbond W25Q80DV data sheet, revision H, clauses below as "WB". It is the member of the W25Q family that the decoder of sigrok knows, and the smallest.

- **Wires.** `SCK`, `MOSI`, `MISO` and one `SS#` for each target, active low. The controller drives all but `MISO`. A target drives `MISO` only while it is selected (BG 4.4.2).
- **Modes** (BG 4.4). CPOL is the level of `SCK` when idle. CPHA = 0: bits are taken at the first and every odd edge and change at the even edges, the first bit is out before the first edge. CPHA = 1: bits change at the odd edges and are taken at the even edges. Mode = 2 x CPOL + CPHA.
- **Times of the bus** (BG 4.4.2, 4.4.3): tL from select to the first edge, tT from the last edge to the end of select, tI between two selects. Each at least half a period of `SCK`.
- **Times of the flash** (WB 9.6, in ns): high and low of `SCK` at least 4, with command 03h at least 6, tSLCH 5, tCHSL 5, tDVCH 2, tCHDX 3, tCHSH 3, tSHCH 3, tSHSL 50. Its output comes 0 to 6 after the falling edge (tCLQX, tCLQV) and is off 7 after the end of select (tSHQZ).

## Works as a controller means

1. **Modes** 0 to 3, set by the host, both directions at once: every transfer sends and receives the same number of bits.
2. **Shape.** High and low of `SCK` are each 40 to 60 % of the period. `MOSI` stands still for at least a quarter of a period before and after the edge that takes it. `SCK` is at its idle level when a select begins and ends, and has exactly the edges of the bits.
3. **Length.** Any number of bytes in one select, 1 to at least 1024, all pairs of contents random. Longer with the host feeding it, tried with 5000: `SCK` may pause between words, the select may not end.
4. **Words** of 4 to 16 bits, not only 8. Goal: up to 32.
5. **Both bit orders**, high bit first and low bit first.
6. **Select times** tL, tT and tI set by the host, from half a period to at least 10 us. Never shorter than asked. How much longer is measured and named.
7. **Several selects**: at least 3, chosen by the host for each transfer. Never two low at once, and the others do not move.
8. **Without a reload** any number of transfers, each with its own target, length, mode, word and rate.
9. **Highest clock**, measured: with a target whose `MISO` comes 0 to 6 ns after the edge, and with one whose `MISO` comes 0 to 20 ns after it. All points above hold at it. A list of the clocks that can be set, or the rule for them, is in the host note.

## Works as a target means

10. **Modes** 0 to 3, 8 bits, high bit first, any number of bytes in one select, at least 1024, both directions at once. Goal: low bit first.
11. **`MISO`** is right from 5 ns before the edge at which the controller takes it until that edge (WB tDVCH and more), and changes only after it. It is driven only while selected, and off at most 200 ns after the end of select. It never drives against a second target.
12. **The select may end anywhere**, also in a byte: whole bytes before it are right, the rest is dropped or told as a part, and the next transfer is right. Edges of `SCK` without select do nothing.
13. **Answers that depend on the command**: the first byte of a transfer chooses what is sent after it, with no byte between them.
14. **Highest clock**, measured one by one: receive only, both directions with data known before, an answer directly after the command, an answer after one byte between. And the shortest tL and tI for each.

## Works with the flash means, chip as controller

15. The model is the part: 1 MB, pages of 256, sectors of 4 KB, its commands, its times, and it refuses what the part refuses. In mode 0 and in mode 3:
   a. read JEDEC ID 9Fh = EFh 40h 14h (WB 8.5.27), manufacturer and device 90h = EFh 13h (8.5.23);
   b. write enable 06h, then status 05h shows WEL (8.5.1, 8.5.4);
   c. sector erase 20h, status is asked until BUSY is 0 (8.5.15), the sector is FFh and its neighbours are as before;
   d. page program 02h with 1 to 256 bytes (8.5.13), again write enable before and BUSY after;
   e. read 03h of any length from any address (8.5.6), also over the end of pages and sectors, at least 1024 bytes in one select, and fast read 0Bh with its 8 clocks between (8.5.7).

## Works with the flash means, chip as a small memory

16. The chip answers a controller as the part does, with a memory of at least 512 bytes. Higher address bits are not looked at. The host sets the identity:
   a. 9Fh, 90h, 05h without a byte between command and answer; 05h may go on for any number of bytes and follows BUSY (8.5.4);
   b. 03h and 0Bh from any address, any length, going on past the end of the memory from its start;
   c. 06h and 04h set and clear WEL. 02h and 20h without WEL do nothing. After each of them WEL is 0;
   d. 02h can only turn ones into zeros, goes round inside the page of 256, and does nothing if the select ends inside a byte (8.5.13). 20h turns the sector into FFh. If the memory is smaller than 4 KB that is all of it;
   e. BUSY is 1 while it works. In that time all commands but 05h do nothing;
   f. the host can put data in, and finds what was written;
   g. an unknown command does nothing and `MISO` is not driven.
17. The highest clock for 9Fh, 05h, 03h (address, then data at once) and 0Bh (8 clocks between), each named. It will be below the 50 MHz of the part.
18. The decoders `spi` and `spiflash` (chip `winbond_w25q80dv`) read all of it as the models do, with both roles.

## Works in part means

One role with points 1, 2, 3, 5, or 10 to 12, at a named clock. All that is missing is named by its number. Dual, quad, write protection, security registers, suspend and power down of the flash are not asked. Two controllers on one bus are not asked.
