# Gray encoder and counter

Put tools/drawn on sys.path, then import graycode as g. Use a fresh reset
and one thread per role, separately. No alphabet. n is 2 through 8.
Bits 0 through n-1 are P0 upwards, push-pull. A position of zero is all low.

## Source

Load with await chip.load(0, g.source(n)). Write g.moves(n, steps) at DATA 0,
then await chip.run(1). Allow 2 us for initialisation before recording.
Send len(steps) to box 0. Read zero from box 0 after the last step. Holds
the last position and halts. Steps is a list of 1..512 (direction, clocks)
pairs from position zero. Direction is +1 or -1. Clocks is the delay before
that step in 60 MHz clocks. The host converts positions to single changes
and rounds cumulative time to 16 clocks. Use 150 clocks at full speed,
75000 at 800 steps/s, longer delays for pauses. Each rounded interval must
be 6..32767 timer units. First transition includes mailbox and start latency.
g.source(n, broken=True) should violate the requested position sequence.

## Counter

Drive the starting position, load g.counter(n) on thread 0 and write
g.table(n) at DATA 256. Run mask 1. Pins are inputs. Allow 3 us with no
change after start. The first sampled position becomes the origin even
mid-path. Each subsequent state must last at least 1.67 us. At pauses
allow 2 us to settle, then read two words at DATA 0. The first is net
displacement modulo 65536, the second is 0 for good or 1 for an invalid
jump. A fault freezes the count and halts. There is no mailbox traffic.
g.counter(n, broken=True) should report the wrong displacement.
