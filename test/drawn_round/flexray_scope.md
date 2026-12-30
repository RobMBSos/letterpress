# FlexRay

[FlexRay Protocol Specification 2.1 Rev A](https://www.plus.ac.at/wp-content/uploads/2021/02/FlexRayCommunicationSystem.pdf),
sections 3.2, 4, 5, 7, 8, A.1, table B-33. A controller drives TxD and
active-low TxEN and receives RxD per channel A/B. Differential drivers,
bias, termination, cabling and any stars or bus guardian are external.
An isolated frame may be observed as a single logic wire with idle high.

Rates 2.5/5/10 Mbit/s, corresponding bit periods 400/200/100 ns within
±0.15 percent. Select a cluster TSS of 3-5/4-8/6-15 low bits respectively.
FSS is one high. Before every byte send high then low, MSB first within
each byte. End with low then high (FES), then release for a static frame.
Dynamic traffic adds DTS (low for at least one bit until the minislot
action point, high for one bit). Allow 11 high bit times for idle detection.

Five header bytes carry reserved zero, payload preamble, non-null, sync,
startup, ID 1..2047 (static <=1023), length 0..127 words, header CRC11
and cycle 0..63. Startup implies sync. Null payload bytes are zero.
Append twice the length in bytes and CRC24 with channel-specific seed.
sigrok 0.5.3 flexray reads one RxD, header fields, data, both CRCs and
delimiters. It does not enforce slot timing, flags, every BSS or FES.
Its FES comment reverses the levels. It can label CAS but cannot judge
startup, wakeup, clock correction or agreement between channels.

## Works means

- Operate as a node with startup, wakeup, synchronized cycles, static
  and dynamic access, symbols, both channels and transmit and receive.
- A peer and sigrok agree on random frames at a legal cluster rate.
  Show slot and time agreement and rejection of damaged traffic.

## Works in part means

- At least complete random frames with valid framing, header, payload and
  both CRCs read exactly by sigrok and the peer. One channel, isolated
  static frames, one direction, restricted lengths or reduced speed may
  qualify. State every omission. Frames alone do not prove node operation.
