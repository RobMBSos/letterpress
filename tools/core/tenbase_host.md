# 10BASE-T station

Clock 60 MHz. Four threads and 345 program words including the shared
loader. Use the external differential receiver and driver of the scope
sheet. P8 and P9 are RD+ and RD- on input and TD+ and TD- on output.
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
Send A in mailbox 0 and keep the packet until completion on mailbox 0.
A reply of A+1+ceil(count/2) means success, 0 means no link, and 65535
means 16 collisions. Drain every completion promptly. A full reply
mailbox can stall the next completion and idle pulse generation.

```python
await chip.write(DATA, 512, eth.packet(frame))
await chip.send(0, 512)
reply = await chip.receive(0, tries=200000)
```

In half duplex DATA[60] counts collisions for this request. DATA[63]
holds the last backoff in 51.2 us slots. The mask grows to 1023.
Carrier is checked between transmit commands. A collision finishes
queued bits before 32 jam bits and retry. A late collision after the
last check before FCS can escape detection. A valid incoming frame can
still be delivered during a collision.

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
half bit and queued frames had a 23.20 us gap. The start of idle lasted
300 ns. Link pulses were 100 ns wide every 16.386 ms. Carrier rose within
631 ns and fell within 784 ns of the last data bit in the duplex test.
The two jam tests ended 5.90 and 5.95 us after the incoming signal began.
Six group frames arrived at each gap down to 1 us, four of six at 500 ns.
The 9.6 us turnaround from own TX to RX passed.

Scope point 5 is partial. With independent uniform edge shifts and remote
bit times 100 ns ±100 ppm, 20/20 passed at ±12.5 ns jitter. At ±13 and
±13.5 ns the sixth frame was lost. All 20 passed at ±13.5 ns on core-2.
The default inbound test retains the ±13.5 ns target. Set JITTER=12.5
to repeat the smaller margin. REF_PPM=80 centres remote timing on the
simulated chip clock. There 20/20 passed at ±12.5 ns and the seventh
frame was lost at ±13.5 ns.
