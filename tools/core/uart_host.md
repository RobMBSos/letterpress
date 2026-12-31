# Full duplex UART

The separate input and output on P8 are RXD and TXD. For flow control
P9 in is CTS# and P9 out RTS#. Thread numbers, pins and RAM are examples.
One TX and one RX thread let the two clocks run independently.

```python
from core import uart
from chip import DATA, MAILBOX
tx, rx = uart.config(3000000, bits=8, kind="even", stops=1)
await chip.write(DATA, 0, tx + rx)
await chip.load(0, uart.sender(), {"BASE": 0})
await chip.load(1, uart.receiver(), {"BASE": 64, "RING": 256})
await chip.run(3)
```

* Allow 25 us plus two bit times of idle after run. To change format or
  rate, finish the current block, drain RX and clear these two run bits.
  Replace just the two 64-word data pages, then run again. No program
  writes. On a shared chip keep the other run bits set. RING must be
  aligned to 256 words. The RX pin in receiver(rx=8) must match config.
* Use 5..9 bits, kind "none", "even", "odd", "mark" or "space" and
  stops 1, 1.5 or 2. config(..., broken=True) reverses TX polarity.
* Put a block of uart.frame(value, bits, kind, stops) words in free DATA,
  for example at 512. Send [512, count] to mailbox 0 in one write.
  Count is positive. Wait for one reply, the address after the block.
  Next blocks may be queued as space permits. Keep continuous runs
  inside one block. There can be idle between blocks.
* In C, put start 0 in bit 0, data in bits 1 up, then optional parity,
  then floor(stops) ones. For a break insert the list returned by
  uart.send_break(bit_times, bits, kind, stops). Each word 0 sends
  16 lows. Follow with 0xffff for a frame of idle.
* RX never waits for the host on a good stream. Read the producer count
  at RX BASE+61 (125) and subtract the consumer count modulo 65536.
  Both start at zero. More than 256 unread entries means overrun.
  Poll before the count can lap. Read DATA at RING+(consumer & 255)
  in bursts, split at wrap. Check the producer again against the old
  consumer before accepting a burst. Advance consumer only after copying.
* uart.received(word, bits, kind) gives (value, error). Shift the word
  right by 15 minus data and parity widths. Mask off the low data bits,
  check parity in software. The first stop is original bit 15. A low
  stop gives "framing", except all samples zero give (None, "break")
  once per low run. On fast RX the event posts on return high. An
  all-zero damaged frame is indistinguishable from break here.
* Optional flow uses uart.sender(9, 9) and uart.receiver(8, 9). CTS#
  gates ordinary frames. RTS# rises at 254 received, leaving two places.
  After draining, set RX BASE+63 to (consumer+254) & 65535 then send
  the single word 0xffff to the idle TX mailbox to lower RTS# again.
  Keep CTS# and RTS# active low. This version may insert idle for CTS#.
* On RP2350 generate or cache the data pages by format. Use SPI DMA
  at 10 MHz for the two bursts and mailbox writes. Budget 1.6 us per
  RAM word plus headers. Preload TX for long simultaneous bursts.
  The ring does not make sustained full duplex possible when the host
  traffic exceeds that bandwidth.

## RTL measurements, CORE_SEED=core-1

* TX 55 words, RX 79, shared loader 7. With CTS and RTS, 74 and 88
  plus the same loader. These are separate threads.
* Nominal 60 MHz. TX repeats each bit k = 2, 4, 6 or 8 letters. Choose
  1..16 ticks per letter to minimize absolute fractional rate error.
  RX uses timer ticks below 19200 baud and 10..16 ticks per bit above.
* Use 300 to 3000000 baud. All 75 formats tested at 3 Mbaud. The
  256-frame 8N1 duplex run passed ±3.289% far clock. On a 64-byte
  8N1 sweep first errors were at −4.5% and +5%. At slower rates
  the test uses shorter bursts. At 300 baud it checks one frame per sign.
* The exploratory 5N1 and 9O1 runs passed at 4.5 Mbaud with 3/16 bit
  of drift. 5 Mbaud failed 5N1 with a fast peer. The API accepts up to
  6 Mbaud for experiments. That is not a guaranteed operating range.

From the root, run the following command separately with FILTER replaced
by f (formats, faults, flow), corners, ceiling, margin or duplex.

```
tools/box.sh "cd test && export CORE_SEED=core-1 && make -j1 SIM=verilator COCOTB_TEST_MODULES=core_round.own_uart COCOTB_TEST_FILTER=FILTER"
```
