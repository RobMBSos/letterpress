# LPC single-cycle interface

Put tools/drawn on sys.path and import lpc. One host OR one selected
peripheral per reset. No alphabet parameters to fill in. Use

    data, programs = lpc.setup(host, kind, write, address=0, payload=b"\0",
                               select=0, waits=0, long=False, error=False,
                               silent=False, broken=False, direct=False)
    for i, program in enumerate(programs):
        await chip.load(i, program)
    await chip.write(DATA, 0, data)
    await chip.run(15)

Threads 0 and 1 listen to LAD in pairs. Threads 2 and 3 drive the two
pairs. All four use voices. P0..3 are LAD0..3, push-pull
when owned with external pull-ups. P8 input is the board's LCLK, P9
is LFRAME# (host output or peripheral input, idle high), P10 input is
LRESET# (hold high during the session). Use equal halves of LCLK.
Allow 50 us after run with LFRAME# high. Start on an idle bus. No recovery
from starting mid-cycle. For host, hold LCLK low while sending any word
to mailbox 0 and for 1 us afterwards. Start clocking with one idle rise.
START is sampled on the next rise. Peripheral waits for LFRAME# to go low.
Use one START clock. Change peer LAD on falling edges for sigrok, release
at turnaround. Deassert peer LFRAME# during high after START. Assert
abort by the falling edge before the first abort sample. Use direct=False
for the decoder. LAD then changes after falling edges. With direct=True
LAD follows rising edges, which confuses that decoder.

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

## Timing limits

The board chooses LCLK, with 100 kHz retained for slow tests. At 33 MHz
there are 1.818 chip clocks per nibble, below the two-clock letter
minimum. No PCI electrical timing claim. Both roles require a peer that
samples at the next rise and leaves the empty turnaround alone.

Direct mode gives the least delay. A queued LAD letter reaches the pins
three to four chip clocks after the rise (50..67 ns). This includes
release. Checking LFRAME# during waits can make the next letter later.
The host also uses a PIN instruction for LFRAME#. None of this meets
the 11 ns output and 28 ns disable limits. With direct=False add half
an LCLK period to the normal LAD timing. An abort during waits takes
a separate path in either mode, since the peripheral must recognise
LFRAME# and cancel both voices.

Measured at the pins, 0.1 MHz steps, equal high and low times. At each
passing rate the peer sampled at the next rise, with at least 7 ns setup,
no changes in the first 2 ns after a rise and no overlapping drivers.

| Role | Pass | Next failure |
| --- | ---: | --- |
| Host | 1.5 MHz | 1.6 MHz, no completion during a firmware read |
| Peripheral | 1.2 MHz | 1.3 MHz, one abort leaves 6.697 ns setup |

In direct mode at those rates, the latest observed regular LAD change
was 66.662 ns for the host and 80.657 ns for the peripheral. Regular
release reached 66.503 and 66.416 ns respectively. Host LFRAME# took
up to 166.670 ns normally and 367.289 ns on timeout. On a peripheral
abort the last release was 784.385 ns after the preceding rise.
The host takes ten instructions (40 chip clocks) to combine each pair
of samples and store the nibble. A sustained firmware read at 1.6 MHz
gives it only 37.5 clocks per nibble.
