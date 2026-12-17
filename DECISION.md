# Decision, 2026-12-16

Base: **Letterpress** (proposals/fable.md). One idea is added from **Twintrace** (proposals/codex.md).

## Why Letterpress
- Its idea is easy to remember and was not found in about 490 public READMEs: store each protocol as a small alphabet of waveforms and recognise it by comparing whole shapes.
- It has a working prototype. Two copies passed 30 of 30 runs with 10BASE-T, low-speed USB, UART and I2C at the same time, with random data and clock offsets up to 1.4 percent.
- It uses about 70 percent of the area. Twintrace uses about half, and the judges favour designs that make the most of it.
- Twintrace has no complete lane yet, and its Manchester receiver passed 16 of 48 cases with half a clock of jitter.

## What comes from Twintrace
The controlled experiment. Letterpress can send a letter with a chosen number of wrong ticks, or flip one chosen bit with the checksum corrected or left as it was. The chip then measures how much error another device accepts. It uses the same unit, wrong ticks, that the receiver already reports.

## State, 2026-12-16
- Done: RTL with host port, two memories and the timing register, the Tiny Tapeout wrapper, 15 tests in `test/test.py` and `test/links.py`, and an independent golden model written only from `docs/ISA.md` (36 tests).
- The official flow runs: LibreLane 3.1.0rc1 with the IHP kit, through `tools/harden.sh`.
- `random_threads` runs four random programs at once and compares the whole data memory with the golden model. 32 seeds agree. It found one rule that was open: `ld` with increment into its own address register keeps the loaded word.
- `random_voices` gives four voices random alphabets and tables, lets them echo what they say and compares every result with the golden model. 48 seeds agree, 2,304 commands. It found four errors, all fixed:
  - The default `lag` was 4 and read the next tick in place of the last one. The right value is 3, and `docs/ISA.md` now says what it means.
  - After a bad echoed letter the voice still judged the letter on the wires and shifted its bit into the data.
  - A bad SAY echo did not stop the command.
  - A SAY echo reported the bit count of the command before, and `stat` showed the bad bit of a result already taken.
- `model_peer` runs 10BASE-T, USB low speed, UART and I2C at once with the chip on one side and the golden model on the other, both ways, with clocks up to 1 % apart. 6 seeds pass.
- `test/standards.py` describes 10BASE-T, USB low speed and I2C from their standards and imports nothing of ours. It checks every edge time, check sum and bit order. `test/test_standards.py` damages good signals and expects each one to be refused. `test/links.py` puts those devices on the other end: Ethernet, USB and I2C in both roles, with clock error, shaken edges, clock stretching, wrong addresses and damaged frames. It found:
  - **A real USB error that our own model shared.** A packet whose last six bits are ones needs a stuffed zero before its end. SPELL now sends the letters without take that follow its last bit.
  - USB refused good packets with edges shaken by 80 ns. With `most=8` it accepts 120 ns in all of 40 trials.
  - 10BASE-T accepted edges shaken by 8 ns in all of 40 trials, 10 ns in 82 % and 13.5 ns in 18 %. Solved with calm tracking, see below.
- **Calm tracking** (word 58, bits 11:8). A voice moves its sampling phase only after a set number of equal votes in a row, and the idle letter of `ETH_RX` is judged apart. In the model 10BASE-T now takes every frame with edges shaken by up to 12 ns, 397 of 400 at 13.5 ns and 360 of 400 at 15 ns.
- `random_ears` compares HUNT, SYNC and READ, with and without tracking, with the golden model on random alphabets, shaken edges and wrong ticks. It found three real errors, all fixed:
  - The chip lost a result that arrived in the same clock in which the one before was taken, or in the two clocks before. The thread reads a result before it takes it.
  - The golden model kept an old candidate letter after HUNT.
  - SYNC: the chip counts the letter that HUNT found as the first of the pair and the model did not. The chip is right, because a receiver that locks on the last K of a USB sync would miss it. `docs/ISA.md` now says so.
- The receive and send registers are cleared at reset, so a read of fewer than 32 bits gives the same value on every chip. Before, the unused bits were unknown until 32 bits had arrived.
- 160 listening cases, 3,377 commands, agree with the golden model. All 16 chip tests pass on the RTL with `SEEDS=8`.
- **Gates.** The netlist of this process has no power pins, and the bench joined them. Fixed. On the gates the test `instructions` then read 36 in place of 556. The chip is right: `mov` copies a register through logic that also sees the old value of the target, and the simulator cannot know that an unknown old value does not matter. The bench now starts every flip-flop and latch at a real value, as silicon does, and the test passes on r6. **All 16 chip tests pass on the gates of r6**, each with one round of random data (`build/glall.sh r6`, four groups at once). Together they take about 41 minutes of simulation, inside the 6 hours of the contest server.
- r2 went through the whole flow. LVS finds 0 differences, so both memories are powered as drawn. The slow corner setup is the only check of the flow that fails.

| Run | Placement density | Slow corner setup before routing | Result |
|---|---|---|---|
| r1 | 78 % | -0.012 ns | Stopped. 34,539 routing violations after the first pass, stopped early. r2 shows that a high first count can still converge |
| r2 | 62 % | +0.097 ns | Routing clean: 0 violations. After the real wiring the slow corner fails setup by 5.11 ns on 612 paths, with 991 slow edges. Typical has 2.18 ns and fast 4.15 ns to spare. Hold passes at all corners. LVS clean |
| r3 | 62 % | +1.58 ns | Routing clean, LVS clean. The slow corner misses by 1.77 ns on 97 paths, all from the number of the thread that executes. Registers, timers and table rows are read one clock early, with larger repair margins |
| r4 | 62 % | +1.59 ns | **Meets 60 MHz at every corner after wiring**: +0.71 ns slow, +3.37 ns typical, +4.95 ns fast, hold, routing and LVS clean, the flow ends without errors. 1,945 edges are slower than the limit set in the slow corner. Results, flags, CRC and mailboxes are read one clock early. Without the USB fix below |
| r5 | 62 % | | With the USB fix. **Meets 60 MHz at every corner**: +0.74 ns slow, +3.44 ns typical, +5.01 ns fast. Hold, routing, antennas and LVS clean. 1,694 edges slower than the limit in the slow corner, 56 illegal overlaps that Magic reports. **The official Tiny Tapeout precheck passes** (`tools/precheck.sh r5`), with the KLayout rules of the factory |
| r6 | 62 % | | Every fix so far, and the flow ends by itself. **Meets 60 MHz at every corner**: +0.75 ns slow, +3.41 ns typical, +4.94 ns fast. Hold, routing, antennas and LVS clean. 1,849 edges slower than the limit in the slow corner, 44 illegal overlaps that Magic reports. **The official precheck passes** |

## Known problems, in order
1. Wiring. Cells fill about 69 % of the area and Metal3 carries about 70 % of its capacity.
2. Timing: solved in r4. Judge it only after extraction, the estimate before routing is about 1 to 5 ns too good.
3. The golden model and the RTL agree on random programs and on echoed commands. Breaks and external ticks are not compared yet. Open questions are in `model/QUESTIONS.md`.
4. 10BASE-T reception under jitter: solved in the model with calm tracking. Frames of 1,514 bytes pass up to 12 ns. `ETH_RX` still needs frames of a whole number of 32 bit words.
5. No formal proofs and no CI yet.

6. The rule checks are off inside `src/config.json`. Run `tools/precheck.sh <run>` on every layout that counts.
7. The IR drop step stops with PSM-0069, so `src/config.json` turns it off. It reports the stripe that joins `VDD!` and `VDDARRAY!` of a memory as a short. The official memory example stops in the same place, and the memory layout has no metal in that gap. LVS confirms the connection in r2.

## Next
A clean layout, the comparison with the golden model, independent checkers, then the public documentation. Submittable version by 2026-12-29. The keep or discard loop starts only when the tests and limits are frozen.
