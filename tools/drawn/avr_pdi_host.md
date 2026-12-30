# XMEGA PDI

Import avr_pdi as p from tools/drawn. Reset between roles. P0 DATA
push-pull when owned, otherwise released with an external pull-up. P1 CLK
push-pull from programmer, idle low before enable. Drive no other pins.
Use 125 kHz nominal (the programmer's rate word is 273 for two ticks per
cycle at 60 MHz). Change DATA on or after falling and hold through high.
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

image, clock, programs = p.programmer(script). Write image at DATA 0,
clock at DATA 960. Load programs[i] on thread i for i=0,1. Run mask 3.
Allow 50 us, then send any word to box 0. Enable and 16 high bits are
automatic. Read box 0 after completion (0 normal, 1 collision and abort).
Each RX token at index i becomes the reply byte at DATA 256+i, with
bit 8 set on bad parity or either bad stop. Clock continues through
arbitrary target idle bits. No timeout if there is no reply. A malformed
reply does not cancel the rest of the script. Restart after completion.
p.programmer(script, broken=True) should violate frame parity.

## Target

image, source = p.target(memory) with 256 initial bytes. Write image at
DATA 0, load source on thread 0, run mask 1. Wait 4 us with clock low and
DATA high, then give 16 rising edges with DATA high. Use 125 kHz or
slower down to 10 kHz, equal halves. Clock pauses of 50 us are allowed.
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
