# Scope: `graycode`, the position of an encoder

This is closer to a signal than to a protocol, and DRAWN.md asks to read it that way. Sources: F. Gray, US patent 2 632 058 (the reflected binary code). Broadcom data sheet AV02-1132EN, HEDS-9040/9140, an optical encoder (pages below). The decoder reads the same code.

- **Roles.** The encoder (source) shows its position. A counter reads it. There is no answer and no clock.
- **Wires.** `d0` to `d(n-1)`, all from the encoder, n from 2 to 8, `d0` is the low bit. With n = 2 this is the quadrature signal of an incremental encoder.
- **Code.** Position p, from 0 to 2^n - 1, is shown as `p XOR (p >> 1)`. A step up or down changes **exactly one** wire, also from the last position to 0.
- **Two wires** (p. 4, 5). Channel A leads B in the direction of the arrow. With A on `d0` and B on `d1` the pins go 00, 01, 11, 10 and the decoder counts up. B before A counts down.
- **Speed.** At most 100 kHz for a full cycle of four states (p. 6), so 400 000 steps in a second, and down to standstill. No source is known to us for more wires: the same number of steps is used there.
- **Tolerance** (p. 6). At a constant speed a state is 90 degrees of the cycle, with an error of 30 at most, so it lasts between 2/3 and 4/3 of its nominal time. At the highest speed the shortest state is 1.67 us. The type `#T00` may have an error of 50 degrees: not asked for.
- **What the decoder reads.** Phase (the position modulo 2^n), increment, count since the start, and with the option `edges` also turns and the rate. It prints a value when it **ends**, so the last position is not printed. Increment is printed only when it changes.
- **What it does not.** It has no idea of an error. If two wires change at once with n = 2 it writes `±π` and does not count. With more wires it counts the jump. The model refuses such a wave.
- **Outside of the chip.** The disc, light, sensors and pull-ups. The third channel I (index) of the encoder: the decoder does not read it. Codes that are not the reflected one, such as those of encoders with a single track. Bounce of mechanical contacts.

## Works means

1. Source: for each n from 2 to 8 a path of at least 200 steps given by the host or made on the chip, with random turns, over both ends of the code and with pauses. The decoder prints the phase and count of every position, in order and no more, and the model finds one wire changing in each step.
2. Source at a constant speed: every state between 2/3 and 4/3 of the nominal time, at the highest speed of 400 000 steps in a second and at one below 1000.
3. Counter: for each n from 2 to 8 it follows a random path of the model, with states down to 1.67 us, changes of direction and pauses, at any phase to the clock of the chip. The host gets the count, over more than one turn of the code, and it is right at every pause and at the end. For n = 2 the count is at least 16 bits long.
4. Counter: if two wires change at once, which is no step, the host learns that there was a fault. It must not become a count without a word.

## Works in part means

One role is missing, or some n, or the highest speed, or point 4. At least one role with n = 2 must hold completely.
