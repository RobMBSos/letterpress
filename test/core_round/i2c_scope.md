# I²C on the two digital pins

[NXP UM10204, rev. 7.0](https://www.nxp.com/docs/en/user-guide/UM10204.pdf).
Numbers below are clauses there. Counts and timeout policy are test requirements.

1. §§3.1.1–4. SDA and SCL each drive zero or release, with pull-ups.
   Observe resolved pins. SDA changes high-to-low for START or repeated START,
   low-to-high for STOP while SCL is high. Otherwise keep data stable while high.
2. §6, Tables 10–11. Test Standard and Fast, goal Fast-mode Plus.
   In that order the SCL limits are 100/400/1000 kHz. Aim at each limit,
   report actual rate, check every period. Times below are ns on digital edges.
   * Minimum LOW 4700/1300/500, HIGH 4000/600/260.
   * Minimum START hold 4000/600/260, repeated START setup 4700/600/260,
     STOP setup 4000/600/260, STOP to START 4700/1300/500.
   * Minimum data hold 0 after falling SCL, setup 250/100/50 before rising.
     Data and ACK valid within 3450/900/450 after falling SCL unless stretching.
     When stretching, meet setup before release (note 3, also note 4 for
     a Fast device stretching on Standard, 1250 ns including rise).
   * Rev. 7 puts bus times in Table 11. Table 10 pad levels, spike filters,
     loading and analog rise/fall need hardware. Budget rise ≤1000/300/120
     and fall ≤300/300/120 on the board. Digital edges alone cannot prove these.
3. §§3.1.5–6,10,12. Controller accepts any 7-bit number, ordinary targets
   0x08–0x77, no reserved-address semantics required. Send address then R/W,
   bytes MSB first, transmitter releases ninth clock for receiver ACK (low).
   Controller NACKs exactly the last read byte. End with STOP.
4. §3.1.10. Many commands per load, independent addresses and lengths.
   Write 0–256 bytes (zero probes address), read 1–256, or write then
   repeated START and read without STOP between. Compare all bytes in order.
   On NACK stop, report write address, write byte index or read address.
5. §§3.1.4,7,9,16. Honor target stretch on any low including ACK and within
   bytes. Wait for actual high. Report occupied bus or stuck SDA/SCL within
   a documented bound and release both lines. Exercise recovery after release.
   I²C sets no timeout. Automatic nine-clock bus clear is optional.
6. §§3.1.5–6,9–10. Target at host-selected address, first write byte sets
   register pointer, following bytes write consecutive registers. Read from
   current pointer, advance on each byte, wrap at declared size. Retain across
   STOP and repeated START. Tell host what was written and where. End on
   NACK, STOP or repeated START. Ignore other addresses including all data
   for a second target. Stretch only for service, document reason and bound.
7. Goals §§3.1.8,11. On arbitration loss release SDA, report loss, leave
   winner's transfer intact. Ten-bit write uses 11110 A9 A8 0 then low byte,
   read uses that pair then repeated START and 11110 A9 A8 1.
