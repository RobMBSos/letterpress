# The sealed round

Every test of a chip is written by people who know the chip. The protocols in this repository were chosen by us, and so were the seeds of the random tests. A reader may fairly ask if we kept the cases that pass.

The sealed round answers that. The files that draw protocols and judge them are published first. Then a public random number that did not exist at that time chooses the protocols. The chip gets each one as a drawing, with no change to its Verilog, and has to say it and hear it. Every result is kept, also a bad one.

## The seed

The seed is round **6753206** of the drand beacon, the default chain of the League of Entropy. Its value comes out on **2026-12-23 at 12:00:00 UTC**. Nobody can know it before, and anybody can read it after at `https://api.drand.sh/public/6753206`.

This file, `test/drawn.py` and `test/sealed.py` were pushed to GitHub before that moment. GitHub keeps the time of the push. The round uses 256 protocols.

## What a seed draws

`test/drawn.py` turns a seed into protocols. It imports nothing of ours and does not know the chip. Each protocol is a line code on one wire:

| Choice | Range |
|---|---|
| Cells in a letter and ticks in a cell | 2 by 4, 2 by 5, 2 by 6, 2 by 8, 3 by 4, 3 by 5, 4 by 4 |
| Clocks in a tick | 2.5, 3, 3.75, 4, 5, 6, 7.3, 8, 10, 12, 16, 25. A letter lasts 24 clocks or more |
| Level of rest | 0 or 1 |
| Letters | Four different drawings: zero, one, start and end. Each cell is 0 or 1 |
| Code | Each bit is its letter, or a one changes the letter and a zero repeats it |
| Check sum | 8, 12 or 16 bits, with a random odd polynomial |
| Data | 16 to 64 bits in a frame |
| The far end | Its clock is off by up to 0.5 %, and every edge moves by up to a quarter of a tick |

That gives 150 kb/s to 2.5 Mb/s. Manchester code is in the family (`0=10 1=01`), and so are pulse width codes like the one of LED strips (`0=100 1=110`). Most draws are codes that nobody uses.

A draw is thrown away whole if it breaks one of these rules, which any code needs to work at all:

- Both data letters have an edge inside, so the ear has something to follow.
- A frame begins with an edge and leaves the wire at rest.
- The start letter cannot be seen in the rest before it or after the end letter.

`python3 test/drawn.py <seed> 20` prints what a seed draws, without the chip.

## What the chip has to do

`test/sealed.py` gives the drawing to one voice of the chip as its alphabet. One program says, 22 words long, and one hears, 36 to 48 words. They are the same for every protocol. Only the alphabet changes.

1. **The chip says three frames.** `drawn.py` looks at the wire in the middle of every tick, from the first edge to the end of the last rest, and each one has to be what the drawing says. Every edge has to sit on a tick within one clock and a half. Then it reads the frames back from those ticks and checks the data and the check sum.
2. **The chip hears four frames** that `drawn.py` sends with its own clock and moving edges. One of them has one letter changed. The chip has to deliver the three good ones exactly and report the wrong check sum of the fourth.

A protocol passes only if all of that holds. The report in `test/sealed/` has one line for each protocol with every number.

Before the round, the judge is judged. A chip that was taught another polynomial, one cell of a letter drawn differently, a clock 2 % fast, or the other code must not pass, and does not.

## Draw your own

Any text is a seed. Docker is the only thing to install.

```sh
tools/sealed.sh "any words you like" 50
tools/sealed.sh drand:6753206 256        # the round itself, once its value exists
```

## Rehearsals

Before the files were published we ran seeds of our own. They are not the round.

| Seed | Protocols | Said and heard |
|---|---|---|
| `rehearsal-4` | 256 | 256 |
| `rehearsal-5` | 256 | 256 |
| `rehearsal-6` | 256 | 256 |

In these 768 protocols the chip said 2,304 frames. All 1,873,848 ticks were as drawn, and the worst edge was 16.6 ns from its place, which is one clock. It heard 2,304 good frames of 2,304 and reported all 768 damaged ones.

How much worse the far end may be, on the 100 protocols of `rehearsal-3`:

| Clock off by up to | Edges moved by up to | Said and heard |
|---|---|---|
| 0.5 % | 0.25 tick | 100 |
| 0.5 % | 0.4 tick | 100 |
| 0.5 % | 0.6 tick | 99 |
| 1 % | 0.25 tick | 100 |
| 2 % | 0.25 tick | 100 |
| 4 % | 0.25 tick | 98 |

## What the first rehearsal taught us

The first rehearsal heard 87 protocols of 100. All 13 misses had cells of four ticks. The alphabet left the first and the last tick of every cell out of the comparison, because an edge may fall there, so two ticks were left in each cell.

That is one too few. The ear may take a letter one tick early or late to follow the clock of the far end. With two ticks in a cell, the wire one tick early looks exactly like the wire one cell earlier. If that happens to be a letter too, the ear follows the wrong one. The manual says that a tie goes to the early side.

The fix is in the alphabet and not in the chip: cells of four ticks now leave out only their first tick. This is a rule for whoever draws an alphabet, and `docs/ISA.md` now says it: **keep three compared ticks in every cell if the ear has to follow a clock.**

## The round

Run once, on 2026-12-27, four days after the value came out, on the files that were on GitHub since 2026-12-20 (commit `f95f554`). `drawn.py` and `sealed.py` had not changed since 2026-12-19.

The seed is `drand 6753206 5f09a4db2c35a9b3fceb731bec7c09afc5d99bed566d88a234dd25b4342cdf94`.

| Protocols | Said and heard | Frames said | Ticks as drawn | Worst edge | Good frames heard | Damaged frames reported |
|---|---|---|---|---|---|---|
| 256 | **256** | 768 of 768 | 617,715 of 617,715 | 16.6 ns, one clock | 768 of 768 | 256 of 256 |

The slowest code ran at 150 kb/s and the fastest at 2 Mb/s. Before the round, the judge refused its wrongly taught chips. The report with a line for each protocol is [in the repository](../test/sealed/drand-6753206-5f09a4db2c35a9b3fceb731bec.json).

The chip in the round is the RTL in Verilator, not the gates.
