# XMEGA PDI

Import avr_pdi as p from tools/drawn. Reset between roles. P0 DATA
push-pull when owned, otherwise released with an external pull-up. P1 CLK
push-pull from programmer, idle low before enable. Drive no other pins.
Both roles default to 125 kHz. Set hz in Hz, with equal clock halves
for the external programmer. The on-chip programmer rounds to
`round(hz * 65536 / 30e6) * 30e6 / 65536` Hz at a 60 MHz system clock.
Change DATA on or after falling and hold through high.
Provide a fresh enable after loading. Neither role joins a running session.

## Programmer

Compose a script by concatenating lists from
p.instruction(name, value=0, size=1, address=0, length=1, mode=0, repeat=1).
Use upper-case names. Feed integers, least significant byte first on wire.

- LDS/STS use length address bytes, size data bytes, each 1..4. STS
  writes value. LD/ST use size, with mode 0 indirect, 1 incrementing,
  2 pointer itself. ST writes value.
- LDCS/STCS use address 0..2 and one byte. CTRL codes 0..7 set guard
  128,64,32,16,8,4,2,2. KEY takes an eight-byte value, e.g. p.KEY.
- REPEAT takes value (extra transfers) in size bytes. Append LD or ST
  with repeat=value+1. For ST put all repeated bytes in value, earliest
  in low bits. For a BREAK append [p.BREAK], twice for double BREAK.
- The script is a list of TX bytes and p.RX or p.BREAK tokens, 1..703
  words. Save the original list to locate replies. No host handshakes
  between instructions. Do not prescribe simultaneous transmitters.

image, clock, programs = p.programmer(script, hz=125_000). Write image at DATA 0,
clock at DATA 960. Load programs[i] on thread i for i=0,1. Run mask 3.
Both voices use the same drawings. Thread 1 clocks continuously during
the script. Thread 0 drives, checks echoes and receives replies.
Allow 50 us (150 us below 25 kHz), then send any word to box 0.
Enable and 16 high bits are automatic. The programmer releases DATA
after each frame. After 12 zeros of BREAK it drives one high bit
before releasing, so even a keeper holding zero sees the end.
Allow extra idle clocks between outgoing bytes. Read box 0 after
completion (0 normal, 1 echo mismatch and abort, 2 missing reply and
abort).
Each RX token at index i becomes the reply byte at DATA 256+i, with
bit 8 set on bad parity or either bad stop. The clock continues while waiting.
The first reply gets up to 8.53 ms waiting for DATA low, then 8.53 ms
to finish, enough for a guard of 128 at 10 kHz. A subsequent byte
gets one 8.53 ms window. Ignore unfinished RX words after abort.
A malformed reply does not cancel the rest of the script. Restart after completion.
p.programmer(script, broken=True) should violate frame parity.

## Target

image, source = p.target(memory, hz=125_000) with 256 initial bytes.
Write image at DATA 0, load source on thread 0, run mask 1. Wait 50 us
with clock low and DATA high for the receiver to load its alphabet.
Give 16 rising edges with DATA high. The external programmer sets the
actual rate. Clock pauses of 50 us are allowed.
Release after the second stop of a read request. The chip waits the
configured guard and releases on the fall after its last stop. Leave
one idle clock after replies. No mailbox traffic. DATA 512..767 holds one
byte per word. DATA 269 sticks at 1 on line error. Recover with 12 zeros
and a high bit. Two such BREAKs are safe.

All eight opcodes. Only the low byte of a memory address selects storage.
Keep entire transfers within 0..255, including increments. Repeat counts
0..255 encoded in 1..4 bytes. Use valid opcodes and register addresses.
No NVM access protection, flash timing, actual MCU reset, invalid opcode
handling or slow-clock disable. RESET reads back the reset status, CTRL
holds only the guard field, KEY can set STATUS bit 1. Control and memory
state survive BREAK. Reset the chip and reload to begin again.
p.target(memory, broken=True) should violate reply parity.

## Clock limits

At 60 MHz, keep the programmer at or below 2 MHz nominal (rate word
4369 gives 1999969.48 Hz). At 2.1 MHz, the start bit can arrive as
the clock goes high. The data voice has to see the falling edge and
launch a command in the low half. It then advances on each fall.

As a target use 10..375 kHz. At 400 kHz, a repeated LD through the
unchanged pointer missed the start of the second reply byte. The target
must advance the byte count, rewind the address and begin the following
frame between the two adjacent rising edges. The 375 kHz tests include
back-to-back instructions, repeated LD and ST in all three modes,
50 us clock pauses, line errors and recovery. No overclock detection.
