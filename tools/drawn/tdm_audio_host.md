# TDM audio

Import tdm_audio as t from tools/drawn. Reset before each run. Call

    data, programs = t.setup(master, tx, slots, width, frames,
                             delayed=True, bck=1_250_000)
    for i, program in enumerate(programs):
        await chip.load(i, program)
    await chip.write(DATA, 0, data)
    # Write TX samples here, then
    await chip.run((1 << len(programs)) - 1)

All flags describe the chip. Master and left-justified slave RX use
threads and voices 0 and 1. Other slaves use thread and voice 0.
P0 BCK rests high before the burst, P1 LRCK low. The master drives both.
P2 DATA comes from the transmitter. Push-pull, data unspecified outside
the burst. No pull needed except in reset. Roles run separately.

- Supply unsigned raw slots in time order, MSB first. For 24 in 32 use
  (sample & 0xffffff) << 8. Write t.pack(slots_in_order, width) at DATA
  128 before run for TX. For RX read frames * slots * width / 16 words
  from DATA 128 after completion and pass them to t.unpack(words, width).
- Frame size 64..512 bits, multiple of 32. Width 16, 24 or 32, at most
  16 slots and 14336 bits per burst. Tested 8x32, 16x16 and 4x24.
  Delayed inserts one initial dummy clock and carries the last bit of
  each frame into the next LRCK pulse. Use delayed=False for left-
  justified. No gaps between frames.
- Allow 50 us after run. As master send any word to box 1 to begin.
  Monitor before sending. The master clocks one period with LRCK low
  before the first frame, then pulses LRCK high for one clock at the
  start of every frame. As slave supply
  BCK with equal halves. LRCK rises on a fall of BCK, high 1..size-1
  clocks. A partial frame before the first low then high of LRCK is
  ignored. The burst then runs by length without re-lock.
- Change incoming data 0..30 ns after falling BCK. As slave supply
  size * frames + int(delayed) rising edges after LRCK starts, then a
  final falling edge to end the last bit. As master the chip ends with
  BCK low. Read 0 from box 0, also 0 from box 1 if master. No error
  codes or watchdog. Missing clocks can stall either direction.
- setup(..., broken=True) should corrupt transmitted sample contents.

## Rates

bck is in Hz. As master the actual rate at 60 MHz is
round(bck * 65536 / 30e6) * 30e6 / 65536. For example, 12288000 gives
12288208 Hz. As slave it is the external clock that sets the rate.
Stay within 4..192 kHz per frame and at least 256 kHz BCK. Burst limits
in MHz from the pin tests, both formats, in steps of 0.1 MHz

| Role | Last pass | Next | Limit |
| --- | ---: | ---: | --- |
| Master TX | 15.0 | 15.1 | One chip clock for some halves, below 18 ns |
| Master RX | 10.0 | 10.1 | Two clocks give only 33.336 ns, too short for the peer |
| Slave TX | 5.4 | 5.5 | First command misses the second fall at some phases |
| Slave RX | 12.5 | 12.6 | A 30 ns peer delay leaves 9.683 ns setup |

Slave TX pre-drives the first level. After the start it follows each
fall in at most four chip clocks. Slave RX finds LRCK by matching both
pins. In left-justified mode a second listener saves the first data bit.

## Continuous transfer

Use frames=None. TX starts with 896 words. Read alternating 0, 1, 0, ...
from box 1 for master TX, box 0 otherwise. On notice n, replace (TX) or
read (RX) t.HALF = 448 words starting at DATA 128 + n * t.HALF. Continue
the packed bit stream across halves, even across a split slot. A notice
means a half has left or entered RAM. It does not mark the pin edge.
Reset to end. A full box loses notices. Late service repeats or loses
data without an error code.

Finish each transfer within 7168 / BCK seconds, including notification
latency. With test/chip.py at 10 MHz SPI, allow two status reads and a
mailbox read (14.85 us), plus 718.55 us to write or 720.15 us to read.
The four-half tests pass at 9.7 MHz (about 739 us per half). At 9.8 MHz
the 731.4 us budget no longer covers that worst case. Use the lower of
9.7 MHz and the role limit, and allow for any host software delay.
At 12.288 MHz only 583.3 us are available. Use a burst there.
