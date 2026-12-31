# Scope: UART, both directions on two wires

There is no standard for the frame. Sources: TI TL16C550C (SLLS177I), the classic UART, clauses below as "550". Maxim application note 2141, "Determining Clock Accuracy Requirements for UART Communications", below as "AN". Nine data bits are not in the 550. They are the frame of 8 bits with one bit more after them, as in most microcontrollers.

- **Wires.** `TXD` out, `RXD` in, high when idle. With flow control `RTS#` out and `CTS#` in, both active low. Logic levels, no line driver.
- **Frame** (550 7.7.7). Start bit low, 5 to 9 data bits with the lowest first, parity or none, stop bits high. Even: the ones of data and parity together are an even number. Odd: an odd number. Mark: the parity bit is 1. Space: it is 0. A receiver looks only at the first stop bit.
- **n** is the number of bits before the stop bit: start, data and parity, so 6 to 11.
- **Sampling** (AN). The receiver starts at the falling edge and looks at the middle of each bit. It can be up to 1/16 bit late. The signal is good in the middle 75 % of a bit on a normal line, in the middle 50 % on a bad one. The error of both ends together may be 5/16 bit at the middle of the stop bit (normal), or 3/16 (bad).

## Works means

1. **Formats.** 5, 6, 7, 8, 9 data bits, each with no, even, odd, mark and space parity, each with 1, 1.5 and 2 stop bits: all 75, set by the host. Both directions may have the same format. The stop time sent is never shorter than asked.
2. **Rates.** 300, 1200, 9600, 115200, 1 000 000 and 3 000 000 baud, and any other rate between them. The highest rate that keeps all points is measured and named.
3. **What the chip sends.** The rate is at most 1 % off, half of the error for a bad line. In each frame an edge that belongs k bits after the start edge comes at most 1 % of that time plus the larger of 1/16 bit and one clock of the chip away from it.
4. **What the chip hears.** The far end may be off by (5/16) / (n + 1/2) and all is still right: 4.8 % for n = 6, 3.7 % for 8, 3.3 % for 9 (8N1), 3.0 % for 10, 2.7 % for 11. Fast and slow, up to 3 Mbaud. Above that rate at least (3/16) / (n + 1/2), 2.0 % for 8N1. The true limit is measured and named.
5. **Both directions at once**, each with its own bytes and its own moment of start, the far end with its own error of the rate.
6. **Back to back.** At least 256 bytes in each direction without one bit time between the frames, with 1 stop bit, at every rate, both directions at once. No byte is lost or doubled as long as the host reads as the host note says. Also bytes with gaps of any length, not only whole bits.
7. **Frames that are damaged** (550 7.7.8). Told to the host at the place of the byte in the stream, each with its own name:
   a. parity error: the parity bit is wrong, the stop bit is right, the byte is given too;
   b. framing error: the first stop bit is low, in a frame that is not all zero;
   c. break: low from the start bit for longer than a whole frame. It is told once, however long it lasts, and gives no bytes;
   d. after each of them the next good byte is right, if the wire was high for 2 bit times before it, after a break for 1.
8. **Not a start** (AN, sample in the middle of the start bit). A low pulse of 1/4 bit or shorter gives nothing, and the next byte is right.
9. **A break is sent** when the host asks, at least as long as asked and at least one frame and one bit, then high for at least 1 bit before the next byte. The bytes before and after it are right.
10. **The ninth bit** and every other data bit is told as it was. Data that are not 8 bits wide are not cut or moved.
11. **The host is late.** If bytes are lost because the host did not read, it can find out (550 overrun error).
12. **Without a reload** the host can change rate and format while nothing is sent, and goes on.
13. The `uart` decoder of sigrok reads the same bytes in both directions, no frame or parity error in good traffic, and the errors and breaks where the test made them.

## Goal

14. **CTS#** (550 7.3). When it goes high before the middle of the last stop bit, the next frame is not sent. When it goes low, sending goes on. No byte is lost or doubled.
15. **RTS#** (550 7.2). It goes high when the chip cannot take more. The far end may still send the frame that has begun and one more. They are not lost. It goes low again when there is room. With both, the host may stop reading for any time and nothing is lost.

## Works in part means

Points 1 to 8 for at least 8 data bits, without parity and with even and odd, up to a named rate. All that is missing is named by its number.

## Outside of the chip

Line drivers (RS-232, RS-485), the levels and the slope of the edges. DTR, DSR, DCD, RI, automatic baud rate, infrared and the direction pin of RS-485 are not asked.
