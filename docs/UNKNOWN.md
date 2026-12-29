# The unknown wire

In the [sealed round](SEALED.md) the chip got a drawing of each code and had to speak it. Here nobody gives it a drawing. The chip listens to a wire that nobody described, the host works out the letters from what the chip recorded, and then the chip speaks the code: new frames with new data and a right check sum, which the far end accepts.

A public random number that does not exist yet draws 256 wires. Every result is published, also the bad ones.

## What happens on one wire

1. **A far end talks.** `test/drawn.py` draws a code, as in the sealed round. The far end sends frames of random data without end. Its clock is off by up to 0.5 % and every edge moves by up to a quarter of a tick. The rests between frames last 3 to 10 letters, mostly not a whole number of ticks. It starts at a random moment, so a recording may begin inside a frame.
2. **The chip records.** It runs the recorder of [tools/taught.py](../tools/taught.py), 16 words: 14,080 samples of the wire, one every two clocks or slower.
3. **The host listens.** `tools/learn.py`, the ear, says how many clocks it wants between two samples, and gets the recording. It may ask for 40 recordings. Then it gives a drawing, or no answer and a reason.
4. **The chip speaks.** It gets the answer as an alphabet, with the two programs of the sealed round, and says three frames of new data. The far end reads each one on its own, from its first edge, on its own real clock. Every tick has to be right in its middle, and so do the length and the check sum.
5. **The chip hears.** The far end says four new frames, one of them with one letter changed. The chip has to deliver three and refuse one.

The chip did not change for this. It records, and it says and hears what it is taught. The thinking is done by a program on the host.

## What the ear knows

| It gets | It does not get |
|---|---|
| The samples, and how many clocks lie between two of them | The seed, the number of the wire, the drawing, the clock of the far end, the data |

It runs in a process of its own, alone in an empty folder, with an empty environment, and gets the recordings through a pipe.

**It knows the family.** The ear was written with the table in [SEALED.md](SEALED.md#what-a-seed-draws): the shapes of the letters, the two codes, check sums of 8, 12 or 16 bits that start from zero, 16 to 64 data bits, all frames of one wire equally long. It was not told the list of clock rates. So this is not a machine that understands any wire. It finds the one drawing, among very many, that explains the recordings.

The ear and the judge were written by two authors who shared the interface only. Neither saw the code of the other.

## How the judge decides

`test/unknown.py` compares signals, not numbers. Two cells of eight ticks are the same signal as two cells of four ticks at half the rate, and both are right.

The judge lets the answer speak one frame for each data bit and one more, and the far end reads them by the true drawing. Letters and check sums only add bits, so if the far end takes these frames it takes every frame that the answer can say. Both drawings have equally many frames, so then they have the same ones.

**Some wires cannot be decided by anybody.** If each bit is its letter, and the frame of ones is a good frame, then every good frame with all its bits turned over is a good frame too. Nobody who only listens can know which letter is the zero. The judge finds these wires by itself, from the true drawing: it looks for a second drawing of the family that makes exactly the same frames and gives them other data. That was so in 38 of 6,000 draws. On such a wire the right thing to say is nothing.

## What counts

| Result | When |
|---|---|
| **Learned and right** | The signal is the same, the far end takes all three frames of the chip, and the chip hears all three good ones and refuses the damaged one |
| **No answer, and nobody can know** | The ear refuses a wire that the judge found undecided |
| **No answer, but it can be known** | A miss of the ear. A crash or a broken rule of the ear is counted here and named |
| **WRONG ANSWER** | The ear gives a drawing of another signal, or any drawing for a wire that has none. This is the worst result |

Two more lines appear if they happen: **a guess** is an answer on a wire where nobody can know, and is never counted as right. **The chip failed** means that the drawing is right and the chip did not pass with it.

Four more wires must give no answer: noise, a wire that never moves, a square wave, and one code outside the family, picked by the seed from four kinds: bytes of a UART, a code without a check sum, a check sum that starts from ones, and frames of changing length.

**The judge is judged first.** An ear that is told the drawing and then changes it must not pass: one cell of a letter, of the start or of the end, another polynomial, zero and one exchanged, the other code, a clock 3 % fast or slow, a word more or less. The far end has to refuse each for the right reason. The unit tests do the same with 60 codes.

## The round

The seed is round **6774087** of the drand beacon, the default chain of the League of Entropy. Its value comes out on **2026-12-30 at 18:00:30 UTC**, 30 seconds after the one of the [public draw](DRAWN.md). Nobody can know it before, and anybody can read it after at `https://api.drand.sh/public/6774087`.

The round has **256 wires with the chip**, and the four wires without an answer once.

This file, `tools/learn.py`, `test/unknown.py`, `test/unknown_chip.py` and `test/drawn.py` are pushed to GitHub before that moment and do not change until the result is in. The report keeps the SHA-256 of each file that takes part, and of the Verilog. There is one round and no second one.

## The result

Not run yet.

## Before the round

These seeds are ours. They are not the round.

| Seed | Wires | Learned and right | No answer, and nobody can know | No answer, but it can be known | Wrong |
|---|---|---|---|---|---|
| `judge-check-1`, without the chip | 200 | 198 | 2 | 0 | 0 |
| `judge-check-2`, without the chip | 1,500 | 1,489 | 11 | 0 | 0 |
| `rehearsal-chip`, with the chip | 64 | 64 | 0 | 0 | 0 |

In the 64 wires with the chip the far end took all 192 frames that the chip said. The chip heard all 192 good frames and refused all 64 damaged ones. The four wires without an answer ran with the chip and the seed `slice check`, and gave none.

On most wires two or three recordings were enough, and never more than 7.

## Try your own wire

Any text is a seed. Docker is the only thing to install, and the first run also builds the simulator.

```sh
tools/unknown.sh "any words you like" 5             # five wires with the chip, about a minute
tools/unknown.sh --silent "any words you like"      # the four wires without an answer, about ten minutes
python3 test/unknown.py --offline "any words" 100   # no chip and no Docker: samples made from the edges
```

The round itself, once its value exists. It took us 4.5 minutes for 64 wires:

```sh
tools/unknown.sh drand:6774087 256
tools/unknown.sh --silent drand:6774087
```

A long run can be cut into slices, also on several computers. The last line adds the reports up to the one that a single run gives, and refuses slices that are missing, there twice, or made with other files:

```sh
FROM=0 TO=128 tools/unknown.sh drand:6774087 256
FROM=128 TO=256 tools/unknown.sh drand:6774087 256
python3 test/unknown.py --add build/unknown/drand-6774087-*.json
```

## What this does not show

- The codes are invented, by `test/drawn.py`. Real protocols have more: addresses, answers, several wires, frames of changing length.
- The ear knows the family. A code outside it gets no answer, at best.
- The far end is a program. Its edges move, but there are no spikes and no noise on top.
- The chip is the RTL in Verilog, not the gates.
