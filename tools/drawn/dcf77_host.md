# DCF77 envelope

Put tools/drawn on sys.path and import dcf77 as d. Reset between roles.
Both use thread 0 alone, no voice. P8 is uo_out[2] from the station
or ui_in[3] into the clock. Push-pull, low between marks, high for
carrier reduction. No antenna or RF.

Use an exact 1600 Hz chip clock during operation, SPI at 200 Hz or less.
For a quick simulation load while stopped at the normal rate, then switch
to 625000000 ps per clock and chip.half = 2500000000 ps before run.

## Station

Prepare bits with d.encode(when, weather, call, summer, change, announce).
when is the datetime of the following local minute, weather an integer
0..16383. The remaining flags are the call bit, CEST, A1 and A2.
The host supplies calendar, zone and leap decisions. Make a list of
(bits, leap) pairs. leap adds a short mark at second 59 and requires A2.
data = d.records(pairs) is one word per second, at most 1024 words.
Load d.sender(), write data at DATA 0 and run mask 1. Send len(data)
to box 0. First rise about a second later. The program sends the whole
sequence, including the last silent second, returns 0 in box 0 and halts.
d.sender(broken=True) should violate mark duration.

## Clock

Load d.CLOCK and run mask 1. It starts by finding a complete rising
edge, even from mid-mark. If it sees at least 950 ms of low before
that edge it treats it as a minute start. An ordinary inter-mark low
lasts at most 900 ms apart from jitter. Otherwise it waits for the
first two-second spacing to synchronise. Marks go to DATA 1 onward.
DATA 0 counts committed records (halts at 1023). A record's low byte
is width in 10 ms units. High byte 0 means normal spacing, 1 means
minute gap, 2 means invalid spacing. Read after the next minute's first
mark has fallen and allow 50 ms for storage. No mailbox traffic.
Pass the words excluding the count to list(d.minutes(log)). It yields
(bits, leap) for each complete minute between observed minute gaps.
Partial, mistimed, wrong-length and bad parity minutes are discarded.
The host checks parity and framing, not calendar consistency. This is
a mark receiver for nominal seconds with small jitter, not an RF filter.
d.clock(broken=True) should fail to decode a complete minute.
