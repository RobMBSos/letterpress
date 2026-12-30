# LPC single-cycle interface

Put tools/drawn on sys.path and import lpc. One host OR one selected
peripheral per reset. No alphabet parameters to fill in. Use

    data, programs = lpc.setup(host, kind, write, address=0, payload=b"\0",
                               select=0, waits=0, long=False, error=False,
                               silent=False, broken=False)
    for i, program in enumerate(programs):
        await chip.load(i, program)
    await chip.write(DATA, 0, data)
    await chip.run(3)

Both threads use their voices to sample LAD. P0..3 are LAD0..3, push-pull
when owned with external pull-ups. P8 input is the board's LCLK, P9
is LFRAME# (host output or peripheral input, idle high), P10 input is
LRESET# (hold high during the session). LCLK 100 kHz, 5 us per half.
Allow 50 us after run with LFRAME# high. Start on an idle bus. No recovery
from starting mid-cycle. Host starts on a falling edge following a high
level after any mailbox 0 word. Peripheral waits for LFRAME# to go low.
Use one START clock. Change peer LAD on falling edges for sigrok, release
at turnaround. Deassert peer LFRAME# during high after START.

## Arguments

- kind is "io" (16-bit address), "mem" (32-bit) or "fw" (28-bit plus
  select 0..15). write is true for writes. The payload is bytes in
  transfer order or bytes(size) when receiving. One byte for I/O and
  memory. Firmware allows 1, 2, 4 and, on reads only, 16 or 128.
  Use an aligned address.
- The host sends the request and listens through short or long SYNC, then
  receives the terminal SYNC, any data and turnaround. No upper wait limit.
  Three absent SYNC clocks cause a four-clock abort. Keep clocking through
  the following idle clock. No retries, DMA or bus master cycles.
- The peripheral is preselected for the kind, direction and byte count.
  Address and select arguments are ignored. It records the actual request,
  without filtering, and sends the supplied reply. Set waits=0..8 short
  or long=True with waits=0..63. error=True sends error and still transfers
  the data. Firmware writes require zero waits, firmware always ready.
  silent=True withholds SYNC until abort. An abort during waits releases
  the bus. No address map, request validation or autonomous memory.
- broken=True violates turnaround in the selected role.

## Results

Read mailbox 0 after the cycle. Host gives 0 ready, 10 error or 15 abort.
Except on abort, DATA 512 onward holds terminal SYNC, then two nibbles per
read byte (none for write), then driven TAR 15. Use lpc.unpack(nibbles)
on just the data. The peripheral gives 0 for completion, 15 for abort.
DATA 512 holds START followed by type (or firmware IDSEL), the address
nibbles high first, firmware size if applicable, write data low nibble
first if applicable, then driven TAR 15. Reset before another cycle.

This is a slow logic demonstration. At 33 MHz there are 1.818 chip clocks
per nibble, below the two-clock letter minimum. Even at 100 kHz the chip
misses the 11 ns output and 28 ns disable limits. It needs a peer that
waits until the next rise to sample and respects the empty turnaround.
