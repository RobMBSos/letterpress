# Full duplex UART

The separate input and output on P8 are RXD and TXD. For flow control
P9 in is CTS# and P9 out RTS#. Thread numbers, pins and RAM are examples.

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
* Write uart.frame(value, bits, kind, stops) words in DATA, for example
  starting at 512. Write uart.order(512, count) at DATA 768. That is two
  words [first frame address, positive count], all within DATA 0..1023.
  Send **only 768**, one word, to mailbox 0 with await chip.send(0, 768).
  A reply is the address after the block. Keep descriptor and frames
  unchanged until this reply. Use separate storage for a pending order.
* One active and one pending order. Read the oldest reply before sending
  a third. Poll the TX input box empty before each word, including wakes.
  A write to a full box sets CONTROL 3 bit 1. Plain TX leaves a pending
  order in the mailbox. With RTS, TX BASE+61 caches a pending pointer
  plus one. If another arrives while this is occupied, TX rejects it and
  writes its pointer plus one to BASE+62. Check CONTROL 3 first, and
  BASE+62 at least 1 us after TX takes the pointer. On error stop sending,
  drain accepted orders, then clear CONTROL 3 bit 1 by writing 2, or
  BASE+62 by writing 0. Resend the same pointer once cleared. A refused
  order never changes the wire or generates a completion.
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
* Optional flow uses uart.sender(9, 9, rx_base=64) and uart.receiver(8, 9).
  Set rx_base to the receiver's BASE. CTS# gates ordinary frames. RTS#
  rises at 254 received, leaving two places. After draining, write
  (consumer+254) & 65535 to RX BASE+63, then send 0xffff to TX between
  orders. A late wake lowers RTS# only if credit remains, even with CTS#
  high or an unread completion. Advance consumer only for actual reads.
  With flow control point 6 holds through 1.3 Mbaud. At 3 Mbaud 8N1
  takes 12 bit times per frame including two extra idle bits.
* On RP2350 generate or cache the data pages by format. Use SPI DMA
  at 10 MHz for the two bursts and mailbox writes. Budget 1.6 us per
  RAM word plus headers. Preload TX for long simultaneous bursts.
  The ring does not make sustained full duplex possible when the host
  traffic exceeds that bandwidth.

## RTL measurements, CORE_SEED=core-1

* TX 58 words, RX 79, shared loader 7. With CTS and RTS, 108 and 90
  plus the same loader. With SPI and I²C controllers (135 and 120)
  the four threads and loader use 460 of 512 words.
* Nominal 60 MHz. TX repeats each bit k = 2, 4, 6 or 8 letters. Choose
  1..16 ticks per letter to minimize absolute fractional rate error.
  RX uses a timer below 19200 baud and 16 ticks per bit from there
  through 3 Mbaud. Both matcher inputs hear RXD. The last 11 samples
  count once and the newest four count again. A start needs 11 lows.
  The middle vote is sample 8. The result is ready at sample 11 plus
  the matcher delay. A low stop waits for high before aborting the
  queued search, so the high between a break and a new start is seen.
* Use 300 to 3000000 baud. All 75 formats tested at 3 Mbaud. The
  256-frame 8N1 duplex run passed ±3.289% far clock. On a 64-byte
  8N1 sweep first errors were at −4.5% and +5.5%. At slower rates
  the test uses shorter bursts. At 300 baud it checks one frame per sign.
* Correction 1 fixed short starts at the fast limit and break recovery.
  36,000 gapless bytes passed at both limits across nine cases.
* Correction 2. A two-word mailbox order could lose its count. The first
  fix (8b54df0) cost 133 words plain, 148 with flow and 500 combined.
  Plain 8N1 took 10.8 bits per frame. The single-word order restores
  gapless TX. RX publishes its count five slots before raising RTS#,
  so a wake based on an older count finishes first.

From the root use filters formats, faults, flow, corners, duplex, recovery,
sample_bounds, stream, adjacent, credits, too_early or pairs (set FLOW=0
or 1, PHASES=18). For stream export CASES=2938656:8:none,2795985:8:mark.
By default stream checks 2000 bytes per sign at ±5/16 bit drift.
```
tools/box.sh "cd test && export CORE_SEED=core-1 && make -j1 SIM=verilator COCOTB_TEST_MODULES=core_round.own_uart COCOTB_TEST_FILTER=FILTER"
```
