# Scope: 10BASE-T, a station on a twisted pair

Standard: IEEE 802.3, clauses 3, 4, 7 and 14. Its text is not free to copy. The numbers of clause 14 are from the public "Embedded MAU Test Suite" 5.2 of UNH-IOL (tests below as "T14.x.y", each names the clause of the standard) and the data sheet TI DP83848 (SNLS266E, below as "DP"). Those marked (*) are from general knowledge of the standard, with its clause, and were not read in the text for this sheet.

- **Wires.** `TD+` and `TD-` out, `RD+` and `RD-` in, as logic levels. Different levels are a signal, equal levels are silence. The receiver before `RD` holds both equal when nobody sends.
- **Bits** (clause 7 (*)). 100 ns each. A one goes from negative to positive in its middle, a zero from positive to negative.
- **Frame** (clause 3 (*)). 7 bytes 55h, D5h, destination 6, source 6, type or length 2, data 46 to 1500, check sequence 4. 64 to 1518 bytes without the first 8. Low bit of each byte first. The check is CRC-32, sent with its highest power first.
- **End of a frame** (T14.1.7, DP T2.16): after the end of the last bit the pair stays positive for at least 250 ns, 300 as a rule, then silence.
- **Link pulse** (T14.1.1, T14.1.9, DP T2.21): positive for about 100 ns, after 16 ms +- 8 ms of silence.

## Works means

1. **A frame is sent** as above, edges at most 11 ns from their place (T14.1.10), average rate as the clock of the chip. Contents random, 64 to 1518 bytes, given by the host without check sequence. The chip adds that, and fills up to 64 bytes when the host gives less than 60.
2. **The end** is positive for 250 to 450 ns, then silent, whether the last bit was a one or a zero.
3. **Gap** (4.4.2 (*)): at least 9.6 us from the end of the last bit to the next preamble, also when the next frame is ready. The real gap is measured and named.
4. **Link pulses are sent** (T14.1.1) 8 to 24 ms after the end of the last frame or pulse, 60 to 200 ns wide (the width that T14.2.4 asks a receiver to take), never inside a frame and never closer to one than 9.6 us. Also when the host does nothing.
5. **A frame is heard** with the clock of the far end 100 ppm off either way, with edges moved by up to +-13.5 ns (T14.2.2), with any end of 250 to 450 ns, and with 7 bytes of preamble of which up to 5 bits are missing at the start (14.2.1 (*)). The limit in ns is measured, if it is lower it is named.
6. **What is heard is told** with length and contents, for frames of 64 to 1518 bytes. Never told as good: a wrong check sequence, less than 64 bytes, more than 1518, not a whole number of bytes, a signal that stops in the middle.
7. **After anything bad** the next good frame is heard. After a good frame the next one is heard after a gap of 9.6 us. The shortest gap that works is measured (47 bit times is what 4.4.2 (*) names for a receiver).
8. **Filter.** Only frames to the own address, set by the host, and to FF-FF-FF-FF-FF-FF are told. The host can switch the filter off. Goal: a multicast address.
9. **Link state** told to the host at any time:
   a. from fail to pass after 2 to 10 good link pulses (T14.3.4), or a frame;
   b. from pass to fail after 50 to 150 ms with neither pulse nor frame (T14.3.1);
   c. pulses that are 7 to 25 ms after the one before are good (T14.3.2). Closer than 2 ms or farther than 150 ms they are not (T14.3.3), and alone they do not bring the link up;
   d. pulses of 60 to 200 ns are heard (T14.2.4);
   e. in fail only link pulses are sent, a frame of the host waits or is refused (T14.3.5), and nothing heard is told (T14.3.6).
10. **Together.** Link pulses are sent and link state is kept while frames come in. A frame that begins 9.6 us after the end of an own one is heard.
11. **Many frames** without a reload, at least 20 each way, short and long mixed, none lost if the host reads as the host note says.

## Goal

12. **Carrier sense** (4.2.3.2 (*)). Before it sends, the chip waits until the wire is silent, then 9.6 us. It knows of a signal at most 1000 ns after its start, and of its end at most 1000 ns after that (DP T2.17, T2.18).
13. **Collision** (4.2.3.2 and 4.4.2 (*)): a signal comes in while it sends. It sends 32 bits more, stops, waits a random number of 0 to 2^k - 1 slots of 51.2 us with k = the smaller of the number of tries and 10, and tries again, at most 16 times in all, then the host is told. If this does not fit, the note names what happens.
14. **Full duplex**: a frame goes out while another comes in, with 12 and 13 switched off.
15. **Bursts of link pulses** (clause 28 (*), DP T2.22): 17 to 33 pulses of 100 ns, 62.5 us or 125 us apart, 16 ms from burst to burst, are what most partners of today send. A burst counts as one link pulse.
16. A pair with its wires exchanged is told to the host (DP: three link pulses the wrong way round).

## Works in part means

Points 1, 2, 5 and 6 in at least one direction. All that is missing is named by its number.

## Outside of the chip

Transformer, filter, line driver with its shape for the cable, the receiver with its threshold, and a clock within 100 ppm. A decoder of sigrok for this does not exist: the judges are the model here and `test/standards.py`, which was written before. Negotiation of the speed is not asked.
