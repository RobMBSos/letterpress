# 10BASE-T station

60 MHz, four threads, 502 words with loader. P8/P9 are RD+/RD- in and
TD+/TD- out via a differential receiver and driver. Equal inputs mean
silence. P10 output is carrier sense.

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

RX uses [224,A) with one guard word. TX uses [A,1024). A=1024 (default)
is RX only, A=224 TX only. A=264 fits maximum TX plus one short RX.
A=984 fits maximum RX plus one short TX. Two full frames cannot fit.

DATA[192] is 1 for link up, 0 for down. Two positive pulses 7 to 25 ms
apart or a valid frame bring it up. The establishing frame is discarded.
A burst counts once. Link times out after about 60 ms without frames or
qualified pulses. DATA[193] counts reversed pulses since the last good
positive pulse. Three suggest swapped wires. DATA[194] is 1 to accept
own, broadcast and the optional group, 0 for all. DATA[195..197] and
[198..200] hold own and group. Change addresses only while idle.

## Sending

At B >= A fit the count (14..1514 octets) then MAC header and payload
below 1024. The chip adds padding to 60, preamble, SFD and FCS.
`await chip.write(DATA, B, eth.packet(frame))` then `await chip.send(0, B)`.
Hold until `reply = await chip.receive(0, tries=200000)`. Success gives
B+1+ceil(count/2), no link 0, bad packet or address 65533, late hit 65534,
16 collisions 65535. A full reply mailbox stalls replies and idle pulses.
Deferral through two link pulses gives 65532. The buffer is free and the
queue advances. Only earlier attempts could have sent bits or collided.

In half duplex DATA[60] counts collisions and DATA[63] holds backoff in
51.2 us slots (mask up to 1023). TX remembers a hit through queued bits,
then jams for 32 bits and retries. Late detection gives 65534 without
jam or retry, independent of slot boundaries. Retry only if duplicates are safe.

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

Three clocks per half bit, 300 ns positive at idle, 100 ns link pulses
every 16.386 ms. Queued TX gap 25.34 us, TX to RX 9.6 us. The crossed
bench received 10/10 frames at 500 ns gaps. Our own test reached 300 ns.
Point 13 partial. Jam ended up to 9.6 us after a hit during preamble
and 7.2 us after one in the last 8 us. Fragments of 1 to 6.4 us in the
preamble gave retry. Hits from about 0.87 us before FCS end to 0.40 us
after gave 65534 in a 175-byte test. Noise shorter than 1 us starting
less than 1 us before the first TX edge can end before that edge yet
cause one jam and retry. A targeted test saw 12/4560, no frames lost.
Point 6 partial. RX accepted 256/256 cuts halfway through the last FCS bit.
At nominal rate 0, 8 and 12 ns skew lost 0/128. At 16.668 ns the crossed
bench lost 0/128 (another run 1/128) at nominal and 3 to 7/128 at +100 ppm.
Point 5 partial. ±10 ns was the largest jitter step with no loss in 6000
mixed frames (3000 each at ±100 ppm, three seeds). At ±11 ns, losses
were 2/6000 on 7a3bd00, 1/6000 on dd9f2d7 and 0/4000 in repeat runs.
Both original losses recur at the same clock phases. Short frames lost 0/18000.
Losses per 1000 mixed frames at ±12 ns were 0–1 at −100 ppm and 0–3 at
+100 ppm. At ±13.5 ns they were 19–39 at −100 ppm and 70–93 at +100 ppm.
SYNC has 8.27 us after lock. RX renews a 6.4 us watchdog.
