# Low-speed USB on D+ and D−

[USB 2.0](https://www.usb.org/document-library/usb-20-specification) unless
marked [HID 1.11](https://www.usb.org/sites/default/files/hid1_11.pdf).
One attached HID mouse or keyboard. Declare the report format and supported
requests. Direct connection only, no hubs, full speed, isochronous transfers,
power management, hot-plug debounce, or analog compliance measurements.

1. §§7.1.7–13. Idle J (D+ low, D− high), K opposite, release between
   packets. 1.5 Mbit/s, source tolerance ±1.5% device, ±0.05% host.
   SYNC KJKJKJKK, NRZI (zero changes state), stuff zero after six ones
   including across byte boundaries and before EOP. EOP drives SE0 for
   two bits (1.25–1.50 µs), J for one bit, then releases. No contention.
2. §§7.1.18.1,19.1. SE0→J to next J→K ≥2 response bit times. Device
   answer ≤6.5 at device pins (<7.5 at captive plug), host answer ≤7.5.
   Device waiting for response times out at 16 to <18 bits, host waits
   ≥18 bits before starting another transaction on no response.
3. §§7.1.7.5–6,12,9.1. Reset SE0 ≥10 ms (root host ≥50 ms overall),
   recovery ≥10 ms, return to address 0 unconfigured even on second reset.
   Frames 1 ms ±500 ns, send low-speed keep-alive (bare EOP) each frame
   without traffic after reset. Receiving one has no transaction effect.
4. §§8.1–6. LSB first, PID complement, CRC5 for token, CRC16 for data,
   7-bit address and 4-bit endpoint. Ignore wrong addresses, bad PID,
   CRC, stuffing and malformed packets. No ACK or state change on damage.
   Retry after loss. Duplicate valid OUT gets ACK without double delivery.
   Repeat unacknowledged IN unchanged. Toggle on success only.
5. §§8.5–6,9.2,9.4. Control endpoint 0, 8 bytes. SETUP + 8-byte DATA0
   gets ACK and restarts control even after STALL. Data starts DATA1 and
   alternates, ends at requested length or short packet (include zero
   length when needed). Status is opposite direction DATA1 zero bytes
   with ACK, IN for no data. NAK when busy, STALL unsupported requests.
6. §§9.2.6,9.4,9.6. Read partial and full descriptors. SET_ADDRESS takes
   effect after status at old address, new address ready within 2 ms.
   SET_CONFIGURATION enables interrupt IN starting DATA0. Standard
   no-data requests finish within 50 ms, reads ≤500 ms per data packet,
   then ≤50 ms for status. Device answers within point 2 on chip even
   when processor is preparing descriptors, class responses or reports.
7. §5.7, HID §§6–7. Consistent device, configuration, interface, HID,
   interrupt endpoint and report descriptors. Fetch report descriptor
   and GET_REPORT. Boot devices also GET/SET_PROTOCOL. Handle SET_IDLE
   or STALL if unsupported. Poll interrupt IN at declared 10–255 ms
   interval, ≤8 bytes. Check NAK when empty and changing input reports.
8. Host performs reset, keep-alive, control transfers and report polling
   against such a device, honors NAK and STALL, validates replies before
   ACK and retries lost or damaged replies without duplicating reports.
