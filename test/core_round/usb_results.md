# Crossed low-speed USB results

**All eight points of the digital sheet passed on aac6cf9.** The claim
of a ±5% peer clock margin failed in both roles. There were no program
corrections. The original verdict and the bench corrections are below.

## After correcting the bench

Verilator, core-1 through core-3. Per seed, 14 passes on the ordinary
tests, two failures on the additional host note checks and two gate
tests skipped. The device clock claim on core-1 was rerun separately.
These are direct wire tests. They do not address hubs, analog compliance,
suspend, resume, hot-plug debounce, full speed or isochronous transfers.

| Sheet | Observed |
|---|---|
| 1 | No contention. J/K, SYNC, NRZI, stuffing, source rates, EOP and release checked on each chip packet. EOP low 1333.44 ns. Device received ±0.049% host rate error, host received ±1.49% device error. Both passed alternating ±119 ns offsets on data edges at nominal rate. |
| 2 | Measured from SE0 to J at the end of one packet to first K of the answer. Device 4.411–5.509 bits, host 3.466–3.709. Device accepted ACK at 15.99 and 16.8 bits, repeated its packet after 17.6 and 18.01. Host accepted a reply at 15.99 bits and waited until the next frame after a missing answer. |
| 3 | Root SE0 50.215484 ms, first token 12.046497 ms after release. Twelve keep-alives 1000.080 µs apart. The device saw 10 ms resets with 10 ms recovery. A reset during a packet restored address 0 and configuration 0. |
| 4 | Bad token CRC5, data CRC16, PID, stuffing, short packets and unrelated tokens ignored. Missing or corrupt ACK caused the same interrupt report to be repeated. A 64-byte OUT sent twice per packet produced 64 bytes once. |
| 5 | Replaced SETUP mid-transfer, ignored stale processor reply, restarted after STALL. Checked DATA1 first, alternation, short and zero-length termination, both status directions, repeated OUT status after lost ACK. |
| 6 | Device NAKed while the processor left SET_ADDRESS unanswered for 45 ms. Old address remained active until status ACK. New address used within 2 ms. Partial and full descriptors, configuration and transfer deadlines checked. |
| 7 | Consistent HID mouse descriptors and 24 input bits. GET_REPORT, boot protocol selection, SET_IDLE, empty endpoint, new reports and lost ACK at 10 ms polling interval. |
| 8 | Chip host enumerated the independent mouse, polled reports and ACKed a duplicate without delivering it again. Lost SETUP ACK, lost OUT ACK, corrupt reports, NAK, STALL and three unanswered attempts exercised. |

The NAK code came on the PATIENCE-th NAK of the same packet. The note
said “more than PATIENCE”. On core-1 both broken variants failed on
CRC16. Replaying the roles separately, sigrok flagged 0xC560 for the
device DATA1 and 0x6B14 for the host SETUP DATA0.

## Comparing the pins

Per seed the ordinary tests gave 282 chip packets, 45 chip reset or
keep-alive events, 341 peer packets and 186 peer signalling events.
All matched sigrok usb_packet and usb_signalling. The 16 deliberately
bad or misaddressed peer stimuli per seed were recorded separately.
The wire model checked the chip's response or silence also in those
cases. The usb_request decoder agreed on all eight control transfers
through GET_REPORT per role and seed, 48 total. Replays use the recorded
edges sampled at 60 MHz with idle padding between packets. The model
checks timing on the original simulator timestamps.

The corrected short Icarus gate run took 601.87 s. One descriptor read
in each role passed. Sigrok matched ten chip packets, ten peer packets,
the peer reset and both requests.

## Peer rate margin outside the sheet

With 32 offsets per role and seed, each sign was tested independently.
The table gives the last accepted offset and the next one tested. These
are observed bounds for particular packets and phases, not guaranteed
receiver limits. At −4.9% and +4.9% neither role acknowledged the test
packet on any seed.

| Receiver | Payload hex | Slower peer, ACK / missed | Faster peer, ACK / missed |
|---|---|---|---|
| Host, core-1 | FFFF9B285E3E6B8A | −2.5 / −3% | +3.5 / +4% |
| Host, core-2 | FFFFAB0B269895E1 | −2.5 / −3% | +3.5 / +4% |
| Host, core-3 | FFFFEF957DDDE319 | −2.5 / −3% | +2.5 / +3% |
| Device, all seeds | C0FFFFFF00000800 | −2.5 / −3% | +3 / +3.5% |

Each host poll started on a fresh chip with a stuffed DATA0 report.
On a miss the next IN got a nominal-rate copy and the host delivered
the eight bytes. The device saw SETUP plus DATA0 and either ACKed
with the correct request in RAM or stayed silent. Sigrok agreed on
all 287 chip packets in these sweeps. It disagreed on 230 of the
282 out-of-tolerance peer packets.

## First run, unchanged bench 86e71c8

Program aac6cf9 staged in e466e7e. With each of core-1, core-2 and
core-3, 4 RTL tests passed and 10 failed. The two short tests were
skipped. Host control OUT with a lost ACK, damaged replies, edge offsets
and delayed replies passed. The other results need separating.

* Six isolated device checks started before any reset. The device was
  silent. The gate device check and the broken device check did this too.
  USB 2.0 §9.1.1 puts the device in Default on reset. It was still Powered.
  Device enumeration included reset and succeeded through the report
  checks. After reset in mid-packet the external host incorrectly used
  the old address for GET_CONFIGURATION (§§9.1.1, 9.4.6).
* In host enumeration the reader consumed ten queued keep-alives during
  the 10 ms between polls and then compared a bare EOP with an IN token.
  Empty frames require these markers (§7.1.12). The limit belonged on
  elapsed time, not on how many markers the reader could consume.
* With PATIENCE set to 2 the host stopped after two NAKs. The note said
  more than two. The third IN never came. This is a host note discrepancy,
  outside the USB rules for NAK (§8.4.5).
* As host, at −4.9% device frequency the chip retried IN instead of
  acknowledging DATA0. From EOP to retry took 861.038, 861.672 and
  861.672 µs in seed order. The first report was FF FF 9B 28 5E 3E 6B 8A
  hex. This contradicts the measured margin in the note, beyond the
  ±1.5% low-speed device source tolerance (§7.1.11).
* Per seed sigrok agreed on 199 chip packets and 30 chip signalling
  events, then decoded the −4.9% peer report as UNKNOWN. On gates the
  host passed and device failed. With broken=True both roles failed,
  only the host for the intended reason (sigrok CRC16 error 0x6B14).

Bench correction 4e91f01 resets both sides and drains frame markers
against a deadline. It checks the NAK result on the second NAK. The
original clock stress cases remain as device_claim and host_claim.
Separate tests cover the USB rate limits. The reader reports out-of-range
peer differences separately, keeping all chip comparisons mandatory.

* In the corrected core-1 device_claim test the ns timestamps
  266187771.548 and 276187771.548 subtracted to 9999999.99999997.
  Commit ac1bbde subtracts in integer simulator ps. The rerun then
  reached −4.9% and failed there, as on core-2 and core-3.
* On gates with a 50 µs SE0 and 50 µs recovery the device gave no
  reset notification. The host passed. RTL reproduced this also with
  a keep-alive or 500 µs recovery. Section 7.1.7.5 permits recognition
  after 2.5 µs but specifies at least 10 ms of SE0 from a hub. Commit
  e56f9e0 uses 100 µs SE0 and 100 µs recovery for the short test only.
  Full reset and recovery timing is covered by RTL.

## Repeating the checks

Run from the root with the simulation and letterpress-sigrok images.
The normal bench includes two deliberately demanding checks of the
host note. Their failures give a nonzero exit even when the USB
checks all pass. For just the standard cases and edge and delay tests
set FILTER='enumerate|control|out|damage|wait|rates|edges|setup'.

```sh
for seed in core-1 core-2 core-3; do
    CORE_SEED=$seed test/core_round/bench_usb.sh
    CORE_SEED=$seed MARGINS=yes test/core_round/bench_usb.sh
done
BROKEN=yes test/core_round/bench_usb.sh
GATES=yes test/core_round/bench_usb.sh
```

By default logs, XML and pins.jsonl are in
`build/usb-$CORE_SEED-$BROKEN-$GATES-$SHORT`. The seed defaults to
core-1 and the switches to no. Set LABEL for a different suffix.
MARGINS=yes appends -margins. For the extra control request comparisons
use the pins from enumeration or the short gate tests.

```sh
docker run --rm -v "$PWD":/w -w /w letterpress-sigrok python3 \
    test/core_round/read_usb.py build/usb-core-1-no-no-no/pins.jsonl --enumerate
docker run --rm -v "$PWD":/w -w /w letterpress-sigrok python3 \
    test/core_round/read_usb.py build/usb-core-1-no-yes-no/pins.jsonl --smoke
```

## The gates again, on the repaired layout

The layout was repaired on 1 January 2027: 30 buffers more, the same logic ([why](../../docs/VERIFICATION.md#slow-edges-and-heavy-loads-in-the-layout)). The short part ran again on its netlist, `gate_level_netlist.v` with the SHA-1 `2f6a56cfd3bdf7e2e747f9b18ccd6eabf52b3afc`. All gate results above are from the netlist before the repair, `b3b2afbff64fa299c31cfbe2df8202fcaddeba01`.

`GATES=yes test/core_round/bench_usb.sh`, Icarus, core-1: one descriptor read in each role passed, the other 16 tests are left out on the gates. sigrok matched ten chip packets, ten peer packets and the peer reset, as before.
