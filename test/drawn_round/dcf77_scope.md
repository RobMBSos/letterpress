# Scope: `dcf77`, the time code of the German long wave transmitter

Source: D. Piester and others, "Time and Frequency Broadcast with DCF77", 43rd PTTI meeting 2011, by the authors at PTB (pages below), and PTB's web page on the time code. ITU-R TF.583 names the same code.

- **Roles.** The transmitter sends, any number of clocks listen. There is no answer.
- **Wire.** One, `data`: 1 while the carrier is reduced (a second mark), 0 otherwise. The sender drives it. A clock gets the same wire from its radio.
- **Signal.** A mark begins with every second. 0.1 s is a zero, 0.2 s a one (p. 188). Second 59 has no mark, so the next mark is second 0 of a new minute.
- **Contents** (p. 187 to 190, figure 4). They describe the minute that follows. The low bit of a number goes first, BCD:
  - 0: always 0. 1 to 14: free contents (weather, warnings). 15: call bit.
  - 16 A1: 1 for the hour before a change of the time zone. 17, 18: `01` is CET, `10` is CEST. 19 A2: 1 for the hour before a leap second.
  - 20: always 1. 21-27 minute, 28 even parity. 29-34 hour, 35 even parity. 36-41 day, 42-44 day of the week (Monday is 1), 45-49 month, 50-57 year, 58 even parity over 36 to 57.
- **Leap second.** That minute has 61 seconds: second 59 has a mark of 0.1 s and second 60 has none (web page).
- **Time.** The source gives nominal lengths and no tolerance. The marks are in phase with the carrier of 77.5 kHz (p. 187), so the model allows one period of it, 13 us, for the length of a mark and for its place on a grid of whole seconds from the first mark on. That is our reading. The error of a real crystal comes on top and is not judged.
- **What the decoder reads.** High for 40 to 160 ms is 0, up to 260 ms is 1. It knows the number of a bit only after a gap of 1.6 to 2.4 s, so **a minute is read only if the silent second before it is in the record**. It prints every field, and `OK` or `INVALID!` for each parity.
- **What it does not.** It does not check that one minute follows the other, or the calendar. Of the leap second it says `Invalid DCF77 bit: 59` and reads on correctly. This warning does not stop it from reading.
- **Outside of the chip.** The carrier, its reduction to 15 %, its phase modulation (p. 191), which carries the same bits, and the radio of the clock. A real wire needs a transmitter or a receiver module.
- **Clock of the chip.** May be slower than 60 MHz (rule 3). The report says how slow.

## Works means

1. Sender: at least three minutes in a row, of which the decoder reads two or more completely, with every field right and every parity `OK`. The model accepts the marks and the step from each minute to the next.
2. Sender: minutes over the end of an hour, a day, a month and a year, both time zones, both changes of the zone with A1, a leap second with A2 and its minute of 61 seconds, random bits 1 to 14 and bit 15.
3. Clock: from the wire of the model alone it finds the start of the minute and gives the host the 59 bits, or the time in them, of each complete minute, no other minute, also after a start in the middle of one. It accepts marks at the ends of the tolerance.
4. Clock: a minute with a wrong parity, a missing mark or a mark too many is not given as a good one. The host may be the one that checks the parity, if it gets the bits.

The host may prepare the bits of a minute. The chip has to make and measure all times by itself.

## Works in part means

The points above hold, but one role is missing, or the minutes of 61 seconds, or point 4. At least the sender with point 1, or the clock with point 3, must hold completely.
