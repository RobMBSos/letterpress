# 10BASE-T station

60 MHz, four threads and 455 words with loader. Use an external
differential receiver and driver. P8/P9 are RD+/RD- in and TD+/TD- out.
Equal inputs indicate silence. P10 output is carrier sense.

```python
from core import tenbase as eth
from chip import DATA
own = bytes.fromhex("02 68 13 c2 74 35")
group = bytes.fromhex("01 80 c2 12 34 56")
A = 700
await chip.load(0, eth.transmit(sense=True))
await chip.load(1, eth.receive())
await chip.load(2, eth.monitor(carrier=10))
await chip.load(3, eth.link())
await chip.write(DATA, 0, eth.config(own, multicast=group, tx_start=A))
await chip.run(15)
```

Allow 30 us for setup. Optional config arguments include tx=(8,9),
rx=(8,9), filtering=True, a 1..65535 backoff seed (default derived from
own), and broken=True to corrupt the transmit FCS. Use sense=False for
full duplex without deferral or collision detection. P10 still works.
On RP2350 use SPI as in test/chip.py. DATA=1, MAILBOX=2, CONTROL=3.
Poll CONTROL[1] bit 4 clear before writing MAILBOX[0] and bit 8 set
before reading it. All addresses are 16-bit words, first octet low.

## Split and link

Keep one split for as many packets as you like. RX uses [224,A) with
one guard word. TX uses [A,1024). Default A=1024 is RX only. A=224 is
TX only. A=264 fits maximum TX plus one short RX. A=984 fits maximum
RX plus one short TX. Two full-length frames cannot fit together.

DATA[192] is 1 for link up, 0 for down. Two positive pulses 7 to 25 ms
apart or a valid frame bring it up. The establishing frame is discarded.
A burst counts once. Link times out after about 60 ms without frames or
qualified pulses. DATA[193] counts reversed pulses since the last good
positive pulse. Three suggest swapped wires. DATA[194] is 1 to accept
own, broadcast and the optional group, 0 for all. DATA[195..197] and
[198..200] hold own and group. Change addresses only while idle.

## Sending

Write eth.packet(frame) at B >= A. This is a count of 14..1514 octets
then the MAC header through payload. Fit the entire packet below 1024.
The chip adds zero padding to 60, preamble, SFD and FCS.
Use `await chip.write(DATA, B, eth.packet(frame))` then `await chip.send(0, B)`.
Keep it until `reply = await chip.receive(0, tries=200000)`.
Success gives B+1+ceil(count/2), no link 0, bad address, extent or length
65533, late hit 65534, 16 collisions 65535. Drain replies promptly.
A full reply mailbox can stall completions and idle pulses.

In half duplex DATA[60] counts collisions and DATA[63] holds the last
backoff in 51.2 us slots. The mask grows to 1023. A hit allows queued bits
then 32 jam bits, backoff and retry. A hit first detected after idle gives
65534 without jam or retry. This cutoff is independent of the 512-bit slot
boundary. Resubmit only if duplicate delivery is safe.

## Receiving

Start head=224, seq=0. Poll DATA[202], the number published mod 65536.
While seq differs, n=DATA[208+(seq & 15)] gives 64..1518 octets from
destination through FCS. Copy ceil(n/2) words at head, wrapping from
A-1 to 224. Ignore the final high byte for odd n. Advance head by that
many words modulo the ring and increment seq modulo 65536. DATA[201]
is the producer's next address. The count is written last.

After copying a frame or batch, return credit in one SPI write to
DATA[189..190] with eth.credits(head, seq, A). The words are (seq+16)
modulo 65536 and head-1 (A-1 if head=224). RX checks the destination
in scratch. A foreign frame uses no ring space. DATA[191] counts valid
addressed drops modulo 65536 when descriptors or words run out or RX
is frozen. Partial writes use free words only. No receive flow control.

To resize, finish queued TX orders. Write 0 to DATA[187] to freeze RX
and poll DATA[188] until zero. Drain published frames with the old A.
Keep seq, reset head and DATA[201] to 224, write credits for the new A
and write the new A to DATA[187] last. Frames may drop during the change.

## RTL limits

TX uses three clocks per half bit. Idle starts with 300 ns positive.
Link pulses are 100 ns wide every 16.386 ms. Carrier asserts and clears
within 1 us. The 9.6 us turnaround from own TX to RX passed.
With CORE_SEED=core-1 the queued TX gap was 25.34 us. Six group frames
arrived at each gap tested down to 300 ns, including the idle pulse.

Point 13 remains partial. Correction 2 checks carrier between FCS halves.
At 900 ns to 7.5 us left the tests saw jam and retry. At 1 to 800 ns left
they saw 65534. No silent success in 66 tests. Longest stop delay 6.85 us.

Point 5 remains partial. With three samples per half bit a displaced edge
can leave four equal inner samples, indistinguishable from idle. Before
correction 2 the crossed bench lost none of 6000 at ±11 ns. At ±12 ns it lost
1/2, 0/1 and 1/2 per 1000 at −100/+100 ppm for the three seeds. At
±13.5 ns it lost 20 to 32 per 1000 at −100 ppm and 69 to 75 at +100.
After correction 2, own_tenbase.jitter_sweep with CORE_SEED=core-1 and
JITTER=11 verified all 1000 frames at each of PPM=-100 and PPM=100.
