# Questions for the ISA, draft 1

Section numbers refer to docs/ISA.md. These are the choices used for comparison.
The examples provide useful checks but cannot settle all of them.

## 2 and 3. Clock order and stopping

* Does a slot see a completion on the same clock? I execute the slot first,
  then the voices. A newly issued command can leave the queue that clock.
  A full queue stalls the slot even if the command will leave on this clock.
  A GET sees a new result on the next slot. Thread 0 has the first slot.
* Is a queued command busy? I include the queue and the final echo lag in busy.
  HALT stops instruction issue only. The voice and watch keep running.
* Clearing run could mean a falling edge or holding the thread in reset.
  I stop on each control write with its bit clear. Writing a stopped thread's
  start address also changes its PC. I keep the mark, return address, CRC,
  buffer and table states. I clear the inspected letter and count with the flags.
* For LD with increment and rd equal to rs, either write could win.
  Settled: the loaded word stays, as in the chip. docs/ISA.md says so now.
* Does STAT show the waiting result or the last inspected one? Bits 15 and
  11 through 0 use the thread's saved fields. Bits 14 and 13 describe the
  pending result. Reading STAT does not inspect or pop it.
* Does a watch release when modular time crosses the half range again?
  I latch expiration until another timer or stop. An already due timer aborts
  immediately. A held GET returns zero data and count, bad and letter 7.
  I suppress break detection while held. A watch at the start of a clock
  takes priority over an old result, even if a timer is issued that clock.

## 3 to 5. Configuration and output

* CFG addresses 59 through 63 have no word. I ignore writes. The model
  reads live configuration except for a drawing already selected for output.
  The ISA does not define changing length or tick source mid-letter.
* Is the first tick aligned to a free-running divider or to command start?
  I drive the first drawing immediately, restart the rate divider for a new
  burst and keep its fraction across consecutive sends. An external tick
  ends the current drawing step, including the first one.
* Does w observe the hear pin or the physical output pin? I use the output
  pin, require both waiting wires high and wait for a fresh synchronized
  sample after release. I then start a full tick at phase zero. This adds
  a guard even if the line was already high. Edge mode waits for a new edge.
* With sendcrc, moving with zeros could mean feeding zero into the polynomial
  or simply shifting. I shift without feedback. sendcrc takes priority over
  update. I change CRC and sending state at letter selection, once per
  consumed bit for CRC. SPELL echo with update uses the transmitted bit only.

## 6. Hearing and results

* Raw bypasses the table membership test, but the subsequent rule says a
  legal letter moves the state. There is no column for an arbitrary raw
  letter. I leave state, data and CRC unchanged for raw, SYNC and SAY echo.
  Count is zero. SYNC starts with no preceding letter, consumes both letters
  and reports q. This preserves the USB state established before HUNT.
* A row with take clear can emit different letters for zero and one in
  section 5. Section 6 allows only the zero column in this case. I apply
  both rules literally. Generated non-consuming rows use identical columns.
* HUNT could seek the best member of its mask or check the global winner.
  I check the global winner, including the lowest-number tie rule, against
  the mask. Tracking compares its distance to the next global minimum,
  even outside the mask. Equality locks to the earlier tick. HUNT updates
  phase and wear but leaves the prior result and last judged letter intact.
* Equal phase scores have no stated order. I prefer on time, then early,
  then late. I carry samples after the winning tick into the next decision.
  I exclude the previous winning tick itself for length one. A tracked
  decision gets at most one judgment per clock.
* READ without HUNT: the manual now asks for a HUNT first. The model counts from command start, the chip judges on the next tick.
  Here the model counts from command start. Across idle gaps I keep the
  phase count paused while the input window continues sampling. The ISA
  could instead keep a running letter boundary after lock.
* Echo lag could delay only the decision or delay the samples too. I sample
  each tick end after lag, including external edges, and judge at the last
  delayed sample. I do not track echo. The next command can start on that
  judgment clock. A bad echo stops further transmission after the letter
  that is already on the wires, as the manual now says. It does not undo bits sent during lag.
* I count accepted bits only, including for a partial bad result. The bad
  letter contributes to wear but does not shift data. All muted gives
  distance 63 and letter 0. I ignore mask bits beyond the configured length.

## 7 and 8. Abort and pins

* Does abort flush an unread result? I discard it along with active and
  queued work, release outputs and retain the shift register, wear, CRC,
  table states and history. Break replaces the result only for an active
  listener, including HUNT and echo. Break wins over tick and queue start.
  A waiting break instruction sees a simultaneous edge in a later slot.
* Only say pin assignments claim outputs. A winning release still overrides
  lower priority drivers. Hear, tick and break assignments do not claim
  pins. P8 through P12 have independent inputs even on output release.
  I read missing pins as high for WAIT, tick and break too.

## 9. Host

* I treat bit 4 as a reset pulse followed by applying run bits. It resets
  voices, manual pins, mailboxes and signals but preserves memories, start
  addresses, registers, marks, return addresses, time, mask and errors.
  Initial unspecified storage is zero, inputs and windows high, pins unassigned.
* I execute SPI effects after the slot and voices. Data memory has one
  pending host access, served on a free clock. A new request replacing it
  sets error 0. Inaccessible program memory also sets that error.
* Does dummy read prefetch consume a mailbox? I peek, then pop only when
  its returned word is fully clocked out. Empty reads return zero. The
  interrupt is level sensitive. Unmapped control reads return zero.

