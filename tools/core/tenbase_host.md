# 10BASE-T station

60 MHz, four threads and 363 words with loader. Use an external
differential receiver and driver. P8/P9 are RD+/RD- in and TD+/TD- out.
Equal inputs indicate silence. P10 output is carrier sense.

```python
from core import tenbase as eth
from chip import DATA
own = bytes.fromhex("02 68 13 c2 74 35")
group = bytes.fromhex("01 80 c2 12 34 56")
await chip.load(0, eth.transmit(sense=True))
await chip.load(1, eth.receive())
await chip.load(2, eth.monitor(carrier=10))
await chip.load(3, eth.link())
await chip.write(DATA, 0, eth.config(own, multicast=group))
await chip.run(15)
```

Allow 30 us for setup. Optional config arguments include tx=(8,9),
rx=(8,9), filtering=True, a 1..65535 backoff seed (default derived from
own), and broken=True to corrupt the transmit FCS. Use sense=False for
full duplex without deferral or collision detection. P10 still works.
All addresses below count 16-bit words. Store the first byte low in
each word. On RP2350 use the host SPI transfers of test/chip.py, with
space DATA=1, MAILBOX=2, CONTROL=3. Poll CONTROL[1] bit 4 clear before
writing MAILBOX[0] and bit 8 set before reading it.

## Link and filter

DATA[192] is 1 for link up, 0 for down. Two positive pulses 7 to 25 ms
apart or a valid frame bring it up. A frame that establishes link is
discarded. Close pulses in a burst count once. Link times out after
about 60 ms without frames or qualified pulses. DATA[193] counts reversed
pulses since the last qualified positive pulse. Three suggest swapped
wires. The program does not swap them. DATA[194] is 1 to accept own,
broadcast and the optional group, 0 to accept all. DATA[195..197] and
[198..200] hold own and group. Omit multicast to repeat own. Change
addresses only while idle.

## Sending

Write eth.packet(frame) at a contiguous free address A in DATA[224..1023].
That is a count of 14..1514 octets then the frame from destination
through payload. The chip adds zero padding to 60, preamble, SFD and FCS.
Use `await chip.write(DATA, A, eth.packet(frame))` then `await chip.send(0, A)`.
Keep it until `reply = await chip.receive(0, tries=200000)`.
A reply of A+1+ceil(count/2) means success, 0 means no link, 65535
means 16 collisions and 65534 means a late hit (see below). Drain replies
promptly. A full reply mailbox can stall completions and idle pulses.

In half duplex DATA[60] counts collisions for this request. DATA[63]
holds the last backoff in 51.2 us slots. The mask grows to 1023.
Checkpoints between commands and near the end of FCS allow 32 jam bits
after queued bits, then backoff and retry. A hit first detected after
idle gives 65534 without jam or retry. This cutoff is independent of
the 512-bit slot boundary. Resubmit A only if duplicate delivery is safe.
A valid incoming frame may still be delivered during a collision.

## Receiving

Start local head=224, seq=0. Poll DATA[202], the number published mod
65536. While seq differs, read n=DATA[208+(seq & 15)]. This is 64..1518
octets from destination through FCS. Read ceil(n/2) words at head, wrapping
from 1023 to 224, and ignore the last high byte for odd n. Advance head by
that many words modulo the 800-word ring and increment seq modulo 65536.
DATA[201] is the producer's next address. The count is written last.

There is no flow control. Keep at most 16 outstanding descriptors and
fit unread data, incoming writes and TX packets in disjoint ring space.
Even rejected frames write scratch data at the producer address, up to
760 words. Schedule large transfers with the peer. Two full-length
frames cannot fit simultaneously, and host SPI overhead limits sustained
throughput. After overrun stop traffic and resync head and seq to
DATA[201..202]. The host must prevent overwrites, including during reads.

## Pin measurements in RTL

Using CORE_SEED=core-1 with the 16,668 ps clock, TX took three clocks per
half bit and queued frames had a 23.47 us gap. The start of idle lasted
300 ns. Link pulses were 100 ns wide every 16.386 ms. Carrier rose within
631 ns and fell within 786 ns of the last data bit in the duplex test.
The two jam tests ended 5.90 and 6.21 us after the incoming signal began.
Six group frames arrived at each gap down to 1 us, four of six at 500 ns.
The 9.6 us turnaround from own TX to RX passed.

Correction 1. Point 13 remains partial. On 17, 61 and 200 byte inputs
hits with 900 ns to 7.5 us left caused jam and retry. With 1 to 800 ns
left the host got 65534. No silent success in 45 tests.

Point 5 remains partial. With three samples per half bit a displaced
edge can leave four equal inner samples. Their distance of four also
denotes idle. On a 1513-byte input word 669 (zero based) was 25BF
instead of 65BF. Three bits later the matcher stopped early. FCS failed.
In own_tenbase.jitter_sweep set CORE_SEED=core-1, COUNT=1000, JITTER=12
and PPM=-100 or 100 relative to nominal. With independent uniform jitter
all 1000 frames passed per sign at ±12 ns. At ±12.5 ns losses were 1
and 0. At ±13.5 ns in 500 each, CALM=12 (default) lost 7 and 4.
CALM=13 lost 8 and 4, CALM=14 lost 12 and 4. RX remains unchanged.
