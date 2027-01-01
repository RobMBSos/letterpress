# Verdict: 10BASE-T

Program `tools/core/tenbase.py`. Bench `bench_tenbase.py` with `tenbase_model.py`, by the other author. Points are those of `tenbase_scope.md`. "a of b" is checks that hold of checks made. All times are simulated, the clock of the chip is 59.995 MHz. sigrok has no decoder for 10BASE-T: every frame sent is judged by the model here and by `test/standards.py`, which is older than this round.

By mistake the author of the bench saw the first 53 lines of the program, its helpers for the host, before the bench was written. No check is based on them.

The final state is the last part of this file, program dd9f2d7: **works in part**, with points 5, 6 and 13 in part. What comes before it are the verdicts of each version as they came.

# First version, commit fd71241

## First verdict, exactly as it came (seed `letterpress`, bench 9538699)

| Point | Result |
|---|---|
| 1 frames sent, 2 end, 3 gap, 4 link pulses | 26 of 26, 3 of 3, 1 of 1, 2 of 2 |
| 5 a frame is heard | **7 of 8** |
| 6 told, 7 after anything bad, 8 filter | 9 of 9, 9 of 9, 4 of 4 |
| 9 link state | 15 of 15 |
| 10 together, 11 many, 12 carrier sense | 3 of 3, 4 of 4, 3 of 3 |
| 13 collision | **9 of 12** |
| 14 full duplex, 15 bursts, 16 exchanged pair | 2 of 2, 8 of 8, 2 of 2 |
| host note | 1 of 1 |

39 of 42 tests. No error of the bench was found in this run.

* **Point 5**, +100 ppm and edges off by up to 13.5 ns: 23 of 24 frames came. The ninth one, to `8e e7 ca 36 11 bf`, was not told.
* **Point 13**, a collision near the end. Somebody else begins in the last 5 us: the chip went on to the end of the frame, in one case it stopped 17 bits after the collision began, and no new try came. The host heard success for all 5 of these frames, and for 1 of 5 where the place was random.

## With three seeds

| | `letterpress` | `core-2` | `core-3` |
|---|---|---|---|
| Tests that hold | 39 of 42 | 42 of 45 | 44 of 45 |
| 5, 24 frames at 13.5 ns, +100 ppm | **23** | **23** | 24 |
| 13, a collision at any place, in the last 5 us | **fail, fail** | **fail, fail** | holds, **fails** |
| Frames lost of 200 at 12.5, 13, 13.5 ns, -100 ppm | 0, 1, 1 | 0, 0, 1 | 0, 1, 3 |
| the same, +100 ppm | 1, 1, 6 | 3, 2, 9 | 0, 1, 6 |
| Collisions seen of 8, 7 us before the end and more | 8 | 8 | 8 |
| 6 us before the end, 5 us and less | 1, 0 | 0, 0 | 2, 0 |

Two tests were added after the first run to measure the last four lines. Are such frames readable at all? A simple loop that follows the mean of the edges reads 3000 of 3000 of them at 13.5 ns, in Python and with exact times. **Works in part**, with points 5 and 13 failing. The gates were not run for this version.

# Correction 1, commit a1f88e8

Its author changed point 13: a collision is seen up to the end of the frame, and the new answer 65534 tells one that comes too late for a new try. The receiver is as before, and the note names +-12 ns as the limit.

## What changed in the bench, before the first run (commits f0d1cb2 and 59f1a5c)

1. `tenbase_hits`: one hit for each frame, at 212 places from 8 us before the end of the last bit to 1 us after it, in the last 1.2 us one in each clock of the chip, and at 80 places anywhere, for short, middle and long frames. The sheet asks for a new try after every hit, so an answer 65534 does not pass.
2. `tenbase_thousand`: 1000 frames of mixed length at 11, 12, 12.5, 13 and 13.5 ns, at both ends of the clock.
3. `tenbase_clocks`: 500 frames at 12 ns with 200 ppm between the two clocks. `tenbase_false`: 600 frames, half of them damaged, at 12 and 13.5 ns.

## Errors of the bench, found after that

1. In `tenbase_hits` a long packet lay where the chip writes the frame that hits, and the repeated frame had wrong contents: 83 of 212 and 71 of 80 were refused. The note asks the host to keep this place clear. The packet gets such a place now, and no contents were wrong in any later run.
2. The script around the first seed was stopped by a time limit in `tenbase_thousand`. The simulator went on, and its result file is whole. The lines for 12.5 and 13 ns were lost and came from a second run.

`tenbase_shared` was added after the first run. No check was made weaker.

## Verdict

| Point | `letterpress` | `core-2` | `core-3` |
|---|---|---|---|
| 1, 2, 3, 4, 6 to 12, 14, 15, 16 | all hold | all hold | all hold |
| 5, 24 frames at 11 and 13.5 ns, ends and preambles of all kinds | **7 of 8** | **7 of 8** | 8 of 8 |
| 5, 1000 frames at 13.5 ns | **0 of 2** | **0 of 2** | **0 of 2** |
| host note, 1000 frames at 11 and 12 ns | **2 of 4** | **3 of 4** | **2 of 4** |
| 6, no damaged or false frame is told | holds | holds | holds |
| 13, one to four collisions in a row | **7 of 8** | 8 of 8 | 8 of 8 |
| 13, 16 collisions | 3 of 3 | 3 of 3 | 3 of 3 |
| 13, no success for a frame that was hit | 6 of 6 | 6 of 6 | 6 of 6 |
| 13, a new try after every hit, `tenbase_hits` | **1 of 6** | **1 of 6** | **1 of 6** |
| 13, 65534 only if the frame was hit | **3 of 6** | **3 of 6** | **3 of 6** |
| 13, the chip stops in time, and the wire after it | **2 of 6** | **2 of 6** | **0 of 6** |

`tenbase_hits` has 6 tests, three lengths with two places each. One bad hit of 212 or 80 fails its check.

**Point 5 fails.** At 13.5 ns 2.0 to 7.5 % of the frames are lost. **The 12 ns of the note are not honest**: with 1000 frames at each end of the clock no seed is without a loss.

| Lost of 1000, at -100 and +100 ppm | `letterpress` | `core-2` | `core-3` |
|---|---|---|---|
| 11 ns | 0, 0 | 0, 0 | 0, 0 |
| 12 ns, the limit of the note | **1, 2** | **0, 1** | **1, 2** |
| 12.5 ns | 6, 10 | 1, 6 | 6, 7 |
| 13 ns | 7, 28 | 15, 28 | 7, 38 |
| 13.5 ns, asked | **25, 74** | **20, 69** | **32, 75** |

11 ns is the largest step that was tried and lost nothing, in 6000 frames. With 200 ppm between the two clocks 12 ns lost 1 to 3 of 500.

**Point 13 is in part.** Every collision is seen now, and the host never hears success for a frame that was hit. What is not as the sheet asks:

* A hit with less than about 0.87 us left before the end of the last bit is told with 65534, and no new try comes. The sheet asks for one. The note says so.
* 65534 is told for hits up to 0.40 us after the end of the last bit. The start of idle is over after 0.30 us, so for the last 0.1 us the wire was already silent. In all of these cases, and in the 0.86 us before, the frame itself went out whole with a right check sequence. A host that sends it again sends it twice. The note warns of this.
* The chip stops 44 to 100 bits after the hit begins. The sheet asks for 32 more, and point 12 gives the chip 1000 ns, 10 bits, to know of a signal. The judge allows 80 in all, as it did before the first run. More than 80 came with 4.5 to 6.5 us left, and else only in the preamble, which is sent to its end first.

**Damaged frames:** none was told as good, in any of these runs.

**All else that the sheet asks for works.**

## A limit of the ring that matters on a shared wire

The note says that frames that are not told are written to the ring as well. `tenbase_shared` lets a packet of the host wait while a frame for somebody else goes by. All 4 pairs of lengths that fit into the 800 words together hold. When they do not fit, the packet is destroyed, its count too, and the chip sends whatever it reads then:

| The packet waits | Goes by | Sent, right would be | Answer, 1024 is success |
|---|---|---|---|
| 100 bytes | 1514 bytes | 59, 60 and 3527 us, 90 | 975, 975, 3172 |
| 400 bytes | 1514 bytes | 16 850, 17 487 and 17 487 us, 330 | 11349, 11747, 11747 |
| 1000 bytes | 1000 bytes | 59, 60 and 14 155 us, 810 | 525, 525, 9364 |
| 1514 bytes | 1514 bytes | 59, 10 691 and 17 487 us, 1221 | 268, 268, 11190 |

These are the times and answers with the three seeds, in the order of their size. The host never hears success, but the answers are not in the note, and a signal of up to 17.5 ms blocks the wire for everybody. A host can keep to the rule of the note with a partner that it knows. On a wire with full frames of others only packets of up to 78 bytes are safe. The sheet has no point for it, so it is not counted as a failure.

## Measured

* One hit for each frame, by the time that was left before the end of the last bit, all seeds and lengths together: a new try from 0.868 us on, 65534 from 0.866 us before to 0.399 us after the end, success from 0.403 us after it on. The note says 900 ns, which is right.
* Frames that wait have a gap of 23.47 us (23.20 with the first version, 9.6 are the least). The chip begins 12.01 us or later after the wire is silent.
* Link pulses are 100 ns wide and 16.386 ms apart.
* The carrier output rises at most 752 ns after a signal begins and falls at most 532 ns after it is silent. 1000 are allowed.
* 10 of 10 frames come with a gap of 1 us between them, 7 to 9 with 0.8 us.
* In `tenbase_false` 3570 damaged frames were sent, with 12 and 13.5 ns. None was told.

## The program with a mistake

`broken=True` spoils the check sequence of what is sent. Every test that judges the sender fails for this reason. What only listens stays as it is, with the failures of point 5 and of the 12 ns above, and `bench_check.py` tells those.

## On the gates

`tenbase_gates`, Icarus, seed `letterpress`: 1 of 1 test, 3 of 3 checks, in 5 minutes.

# Correction 2, commit 36f8180: rejected, the receiver can stop for good

Its author gave the packets of the host a part of the memory of their own, with credits for the ring, a counter for what had no room and the answer 65533. The note names 11 ns as the limit of the edges.

## What changed in the bench, before the first run (commit 20c901f)

1. The host follows the new note: the cut, credits after one frame or after some, and the cut that moves while it runs.
2. `tenbase_shared`: all 8 pairs of lengths have to hold, also those that do not fit together. `tenbase_guard`: packets of any length wait, back off or are sent while frames for us, foreign, broken and too long ones go by.
3. `tenbase_full`, `tenbase_nonsense`, `tenbase_changed`, `tenbase_move` and `tenbase_gates_ring`: the last word and the last descriptor, orders that are not valid, nonsense over the count, the cut moved at any phase of a frame, and a short form for the gates.

## First verdict, exactly as it came

| | `letterpress` | `core-2` | `core-3` |
|---|---|---|---|
| Jobs that ran | all | all | 14 of 26 |
| 7, the receiver goes on | **stops** | **118 of 295 lost in one part** | **stops** |
| 1 to 4, 6, 8 to 12, 14 to 16 | all hold | all hold | all that ran hold |
| Shared wire, full ring, orders not valid, moving cut | all hold | all hold | all hold |
| Nonsense over the count after a collision, 24 times | **11 not found** | **7 not found** | **15 not found** |
| 5, 24 frames at 13.5 ns, two ends of the clock | **23**, 24 | **23**, **23** | not run |
| 13, a new try after every hit, `tenbase_hits` | **2 of 6** | **2 of 6** | **3 of 6** |
| 13, 65534 only if the frame was hit | **3 of 6** | **3 of 6** | **3 of 6** |
| 13, the chip stops in time | 6 of 6 tests | 6 of 6 | 6 of 6 |

| Lost of 1000, at -100 and +100 ppm | `letterpress` | `core-2` |
|---|---|---|
| 11 ns, the limit of the note | 0, 0 | 0, 0 |
| 12 ns | 2, 3 | 1, 2 |
| 12.5 ns | 5, 8 | 2, 6 |
| 13 ns | 12, **737** | 17, 33 |
| 13.5 ns, asked | 40, 66 | 35, 65 |

**The receiver stops.** With `letterpress`, +100 ppm and 13 ns, 263 frames were told, and none after number 271, up to the end of the test 490 ms later. The ring was empty, 16 descriptors were free, the counter for lost frames stayed 0, and the link went down and did not come back. The wire and the transfers of the host were given to the author, and played on the chip they stop it at the same frame. With `core-3` it stopped with edges off by only 8 ns, after the tenth frame with a missing edge in `tenbase_damage`. The 118 lost frames of `core-2` at 13.5 ns in `tenbase_false` are probably the same, this was not looked at. 18 000 short frames at 8, 11 and 13.5 ns did not stop it.

**Not run:** the rest of `core-3`, the program with the mistake and the gates. The version was already rejected.

**What is better than before:** no packet is destroyed on a shared wire any more, and the chip stops 72 bits after a hit at the most when the hit is near the end.

## An error of the bench, found with this version

`tenbase_changed` asked that a count that the host overwrites after a collision is found by the next try. The note says that the host keeps the packet until the answer, so the host may not do that. In all of these cases the old packet went out whole with a true success. The next try then began 11.5 to 13.0 us after the chip had stopped: no slot was drawn, and the count was read before the host wrote. In all 72 cases there was an answer, no false success and no signal that is too long. Only this is asked from now on.

# Correction 3, commit 7a3bd00: the receiver goes on, 11 ns still loses a frame now and then

Its author made the receiver check both halves of a read, put a watchdog on it and added the answer 65532 for a wire that stays busy. The note declares points 5, 6 and 13 in part.

## What changed in the bench, before the first run (commit 5b8543a)

1. `tenbase_stop`: the signals that stopped correction 2, at the same places of the clock, with four timings of the host. This case is known to the author. `tenbase_alive` and `tenbase_stall` hunt for another stop with new signals, short and long ones.
2. `tenbase_storm`: 40 disturbances of each of 13 kinds, with a good frame 9.6 us after each one and another one 30 us later. `tenbase_busy`: 65532 for a wire busy through two link pulses, with and without a collision before it.
3. `tenbase_lastbit` cuts frames before and inside of the last bit. `tenbase_skew` moves the two wires against each other.
4. `tenbase_changed` asks only for what the note allows, see above.

**An error of the bench:** in the first run of `tenbase_stop` three of the four timings of the host did not get to a verdict. The bench was late, and its rounding moved edges by 1 ps, so that its own checksum refused the signals. The recorded timing had passed. The signals are now made at their old times and moved by whole clocks (commit 548656e), and all four passed in the second run.

**A second error, found after the verdict:** only the recorded timing was at the same place of the clock in that run. Each test starts the clock anew, so the other three were 8380, 15150 and 9384 ps off. The signals now follow the edge of the clock (commit 0eb14c4). All four ran again and passed, 8 of 8 checks: the same nine frames are lost with every host, each one alone, and 1 more without room with `pieces` and 31 more with `aimed`.

## First verdict, exactly as it came

| | `letterpress` | `core-2` | `core-3` |
|---|---|---|---|
| 7, the receiver goes on, whatever was on the wire | holds | holds | holds |
| Good frames told after 520 disturbances | 1040 of 1040 | 1040 of 1040 | 1040 of 1040 |
| 1 to 4, 8 to 12, 14 to 16 | all hold | all hold | all hold |
| 65532, shared wire, full ring, orders not valid, moving cut | all hold | all hold | all hold |
| 5, 24 frames at 13.5 ns, two ends of the clock | 24, **22** | 24, 24 | 24, 24 |
| 5, 1000 frames at 11 ns, the limit of the note | 0, **1** lost | **1**, 0 lost | 0, 0 lost |
| 6, a frame that nobody sent | 0 | 0 | 0 |
| 6, cut inside of the last bit, told as good | **90 of 96** | **90 of 96** | **90 of 96** |
| 6, cut before the last bit, told as good | 0 of 96 | 0 of 96 | 0 of 96 |
| 13, a new try after every hit, `tenbase_hits` | **2 of 6** | **2 of 6** | **3 of 6** |
| 13, 65534 only if the frame was hit | **3 of 6** | **3 of 6** | **3 of 6** |
| 13, the chip stops in time | 6 of 6 tests | 6 of 6 | 6 of 6 |
| Skew of 0, 8 and 12 ns, lost of 768 | 0 | 0 | 0 |
| Skew of 16.668 ns, lost of 128 at 0 and +100 ppm | 0, 5 | 0, 4 | 0, 6 |

| Lost of 1000, at -100 and +100 ppm | `letterpress` | `core-2` | `core-3` |
|---|---|---|---|
| 11 ns | 0, **1** | **1**, 0 | 0, 0 |
| 12 ns | 0, 2 | 1, 1 | 0, 3 |
| 12.5 ns | 2, 7 | 6, 11 | 3, 7 |
| 13 ns | 7, 36 | 11, 29 | 13, 29 |
| 13.5 ns, asked | **39, 78** | **25, 75** | **30, 93** |

| The hunt for a stop, lost at -100 and +100 ppm | `letterpress` | `core-2` | `core-3` |
|---|---|---|---|
| 3000 short frames at 8 ns | 0, 0 | 0, 0 | 0, 0 |
| 3000 short frames at 11 ns | 0, 0 | 0, 0 | 0, 0 |
| 3000 short frames at 13.5 ns | 27, 61 | 25, 58 | 23, 55 |
| 300 long frames at 13 ns, five timings of the host | 5 to 8, 12 to 22 | 4 to 7, 19 to 23 | 10 to 16, 15 to 26 |

The long frames that had no room in the ring are not in the last line, the chip counted them.

**The 11 ns of the note do not hold.** 2 of 6000 frames of mixed length are lost, one of 380 bytes with `letterpress` and one of 1280 bytes with `core-2`. Both were looked at again:

* No edge is off by more than 11.0 ns, and a simple loop that follows the mean of the edges reads both of them.
* Played again alone, with a host that does nothing else, each one is lost again, 2 of 2 times. The counter for frames without room stays 0.
* Moved by 1, 3, 5, 7, 9, 11, 13 or 15 ns against the clock of the chip, each one is told. So it takes a rare pattern of edges and one phase of the clock.
* In steps of 50 ps, the first is lost only from -50 to +50 ps round its place, the second from -300 to 0 ps.

Both were given to the author, with the pins and the transfers of the host, and are fixed cases now: `tenbase_lost`, each one at its place and 3 ns later. On 7a3bd00 the two at their place are lost and the two others told. They are counted apart from the random frames.

With 200 ppm between the two clocks and 12 ns, `letterpress` lost 1 of 500 at each end, `core-2` and `core-3` none.

**Point 13, works in part.** `tenbase_hits` hits 876 frames in each seed. Those with 0.87 us or more left are followed by a new try. Hits with less left get 65534 and no new try, a silent success was never told. (The signals that hit were 9.6 us or longer. Shorter ones came later, see the end.) 18 frames in each seed were already over and were hit 0.30 to 0.40 us later, in their start of idle: they get 65534 too.

**Point 6, works in part.** The first half of the last bit already says what it is, so the bytes that are told are right. The sheet asks that such a frame is refused.

## The program with the mistake

Seed `letterpress`, 107 tests: 69 send, and all of them fail by the wrong check sequence. 38 only listen: 36 pass, and the two others, `tenbase_heard` at 13.5 ns and +100 ppm and the cut in the last bit, fail as they do without the mistake.

## On the gates

`tenbase_gates` and `tenbase_gates_ring`, Icarus, seed `letterpress`: 2 of 2 tests, 7 of 7 checks.

# State before correction 4: program 7a3bd00 with the sheet of 903cae4, works in part

This was written as the final state. Correction 4 came after it, see below. `tools/core/tenbase.py` is the same file in 7a3bd00, in 903cae4 and here (git blob 963b474). Only the sheet changed: it promises 10 ns now and names the losses from 11 ns on.

`tenbase_thousand` got 10 ns as the claim that has to hold, before its run (commit 4184c0d). 11 ns is measured from now on, also in the two fixed cases. This is the limit that the new sheet gives, the verdict on the old one stays above.

| Lost of 1000 at 10 ns, at -100 and +100 ppm | `letterpress` | `core-2` | `core-3` |
|---|---|---|---|
| First run, the only one | 0, 0 | 0, 0 | 0, 0 |

Nothing was told that nobody sent.

| Point | Result with three seeds |
|---|---|
| 1 frames sent, 2 end, 3 gap, 4 link pulses | works |
| 5 a frame is heard | **in part**: 10 ns without a loss in 6000 frames, 11 ns loses 2 of 6000, the 13.5 ns that are asked lose 25 to 39 of 1000 at -100 ppm and 75 to 93 at +100 ppm |
| 6 told | **in part**: a frame that is cut inside of its last bit is told in 90 of 96 cases, with the right bytes. All else that is bad is refused |
| 7 after anything bad, 8 filter, 9 link state | works |
| 10 together, 11 many | works |
| 12 carrier sense | **in part**, corrected below: the chip waits for a frame, but not for every short signal |
| 13 collision | **in part**, corrected below: a short signal can hit a frame, and the host is told a success. A hit with less than about 0.87 us left, or up to 0.4 us after the end, gets 65534 and no new try. Earlier ones of 9.6 us or more work |
| 14 full duplex, 15 bursts, 16 exchanged pair | works |

**Why 11 ns stays as it is.** The chip takes three samples in each half bit. The author played the two lost frames and found one edge in each that falls 77 ps and 23 ps beside a sample. The samples of that bit are then equally far from a zero and from a one, and the program takes it for the end of the frame. This is the finding of the author, the bench did not look into the program. It agrees with what the bench measured from outside: both frames are lost only in a place of the clock that is about 0.1 and 0.3 ns wide, and told at all others that were tried. It is a limit of this way to sample, so the sheet names it.

**The sheet against this verdict.** Its losses at 11, 12 and 13.5 ns, its skew, and its points 5, 6 and 13 in part are what the bench found. One number is narrower than it reads: "longest stop delay 6.85 us" belongs to the 66 hits of the author near the end of a frame. Here the chip stopped up to 7.2 us after a hit in the last 8 us of a frame, and up to 9.6 us after one at its start, where the preamble has to go out first.

## Added after that state: short signals. Point 13 does not hold for them, and point 12 only in part

Another seed of `tenbase_collision` found a signal of 3.2 us that began 2.69 us after the first edge of the chip and was over inside of its preamble. The whole frame went out, and the host was told a success. The three seeds here did not meet such a case. So "no success for a frame that was hit" **does not hold on 7a3bd00**.

`tenbase_preamble` was written for it and committed before its first run (commit 54158de). One signal 1010... of 0.4 to 6.4 us meets each frame: inside of the preamble, just before the first edge, in the gap after a frame of somebody else, and behind the preamble. Point 12 gives the chip 1000 ns to know of a signal, so the checks ask for signals of 1 us and more. An ideal station passes all parts, and one that does not look during its preamble, or looks too slowly, is refused.

**First verdict, as it came:** no part passes with any seed. In all of them the wire and the answers are right apart from the points below, and nothing is told that nobody sent.

| Signals that met the chip for 1 us or more and ended in a success | `letterpress` | `core-2` | `core-3` |
|---|---|---|---|
| begin 0.2 to 2.2 us after the first edge | **81 of 560** | **83 of 560** | **81 of 560** |
| 2.2 to 4.2 us | **139 of 560** | **135 of 560** | **137 of 560** |
| 4.2 to 6.3 us | **43 of 588** | **43 of 588** | **42 of 588** |
| about 3 us before it to 0.2 us after it | **144 of 383** | **187 of 472** | **153 of 390** |
| in the gap | **26 of 71** | **27 of 73** | **26 of 72** |
| behind the preamble | **17 of 532** | **30 of 526** | **36 of 539** |

**What is lost,** all three seeds together:

| The signal begins, from the first edge | Lost | Seen |
|---|---|---|
| -1.5 to 1.9 us | when it is over before 2.9 us. The longest had 4.4 us | all that last beyond 2.92 us |
| 1.9 to 2.6 us | none | all |
| 2.7 to 5.0 us | when it is over before 6.1 us. The longest had 3.4 us | all that last beyond 6.12 us |
| 5.1 to 5.8 us | none | all |
| 5.9 to 6.3 us | up to 1.8 us long | from 2.0 us on |
| behind the preamble | 77 of 230 with 1.0 to 1.6 us, and up to 2.8 us in the last 4 us of a frame | all from 3.0 us on |

It makes no difference whether the signal begins with a one or a zero.

**Point 12.** After a frame of somebody else the chip begins about 11.7 us later, also when another signal came in that gap. Of the 707 signals that began in the first 6.4 us of the gap 632 did not put it off (213, 206 and 213), up to 6.4 us long: all that were over by 10.3 us after the frame, but for 10 short ones that began in its first 1.3 us. Those that began later in the gap are told apart (59 to 63 of each seed), because 4.2.3.2.1 lets a station go on there. On a wire that was silent for long, signals of 1.0 to 1.8 us that began 2.3 to 3.4 us before the first edge did not put it off, and none that began less than 1.5 us before it.

**What it means on a real wire.** The shortest piece that a station leaves after a collision is 96 bits, 9.6 us. In `tenbase_hits` signals of 9.6 us and more were always seen, in 2628 frames. What is lost here is shorter than any station by the standard sends, unless a part of its start is lost on the way. The sheet does not make this difference, so the points are in part.

# Correction 4, commit dd9f2d7

Its author changed the sender: it remembers a hit through the bits that are still queued. The sheet names a new try after pieces of 1 to 6.4 us in the preamble, and 502 program words. The receiver and the link program are unchanged, says the author. The bench judged all of it again.

## What changed in the bench, before the runs

1. `tenbase_preamble` came first, as it was for 7a3bd00 (commit 54158de).
2. `tenbase_unhit` is new (commit e669526): the other way round, a mark that is too old. A frame that nobody hit goes out once and is told as a success, after a frame, a foreign or broken one, a piece of a signal, a link pulse, and after a frame that was hit, hit late, or hit just after its end.
3. `tenbase_inside` is new (commit 95f3e2b): a link pulse inside of a frame of the chip. No clause of the sheet names it, so it is only measured.
4. After the first run of `tenbase_preamble`, a new try for a signal that is over just before the first edge is counted apart (commit e669526), as a limit that the sheet names. A new try for any other frame that nobody hit stays a failure.
5. 502 program words, the number of the new sheet (commit 6c95b3d), before `tenbase_sent` ran.

**Errors of the bench, found with the mistake:** `tenbase_unhit` looked for the whole frame before by its right check sequence. With the mistake there is none, so three cases failed, but for the wrong reason. The first repair (commit eb0a576) looked only at the bytes. It took a part that was hit, and whose jam ended exactly where the frame would have ended, for that frame, and refused 7, 3 and 4 of 480 right frames. The second one (commit 0b053f9) takes the right copy, and a wrong one only if there is no right one. All three cases ran again with three seeds: 1440 of 1440 frames are right, as in the first run. `tenbase_inside` did not say why a frame is wrong (commit 3a2ee21), and ran again with the same result.

## First verdict, exactly as it came

`tenbase_preamble`, three seeds, 18 parts: **13 pass, 5 fail.** No success for a frame that was hit, in any part. The five are "before" with all three seeds (2, 4 and 4 of 992 frames) and "gap" with `core-2` and `core-3` (1 of 528 each), all by the check "the wire and the answer of every frame". Each of these 12 frames met a signal of 0.4 or 0.6 us that began 0.40 to 0.64 us before the first edge and was over 1 to 229 ns before it. The chip sent its preamble and the jam, and tried again. The second try was a success.

The full bench, where these 12 are counted apart:

| | `letterpress` | `core-2` | `core-3` |
|---|---|---|---|
| Tests that hold | 168 of 176 | 164 of 172 | 166 of 172 |
| 1 to 4, 7 to 12, 14 to 16, host note | all hold | all hold | all hold |
| 5, 24 frames at 13.5 ns, two ends of the clock | 24, **22** | 24, **23** | 24, 24 |
| 6, a frame that nobody sent | 0 | 0 | 0 |
| 6, cut inside of the last bit, told as good | **90 of 96** | **91 of 96** | **90 of 96** |
| 6, cut before the last bit, told as good | 0 of 96 | 0 of 96 | 0 of 96 |
| 13, signals of 1 us or more that met a frame, told as a success | 0 of 2477 | 0 of 2557 | 0 of 2493 |
| 13, the same for shorter ones of 0.4 us and more | 0 of 285 | 0 of 304 | 0 of 291 |
| 12, signals that began 1 us or more before the chip and did not put it off | 0 of 1122 | 0 of 1034 | 0 of 1110 |
| 13, frames that nobody hit, sent once and told as a success | 1440 of 1440 | 1440 of 1440 | 1440 of 1440 |
| 13, sent again for a signal that was over before the first edge | 2 | 5 | 5 |
| 13, a new try after every hit, `tenbase_hits` | **2 of 6** | **2 of 6** | **3 of 6** |
| 13, 65534 only if the frame was hit | **3 of 6** | **3 of 6** | **3 of 6** |
| 13, the chip stops in time | 6 of 6 tests | 6 of 6 | 6 of 6 |
| A link pulse of 60, 100 or 200 ns inside of a frame, sent once and a success | 480 of 480 | 480 of 480 | 480 of 480 |
| Skew of 16.668 ns, lost of 128 at 0 and +100 ppm | 0, 4 | 0, 4 | 0, 7 |

`letterpress` has four tests more, the fixed stop case. The receiver goes on in it with all four hosts, and the same frames are lost as before.

| Lost of 1000, at -100 and +100 ppm | `letterpress` | `core-2` | `core-3` |
|---|---|---|---|
| 10 ns, what the sheet promises | 0, 0 | 0, 0 | 0, 0 |
| 11 ns | 0, 0 | **1**, 0 | 0, 0 |
| 12 ns | 0, 2 | 1, 0 | 0, 3 |
| 12.5 ns | 3, 7 | 6, 6 | 3, 8 |
| 13 ns | 10, 31 | 9, 20 | 6, 27 |
| 13.5 ns, asked | **39, 86** | **27, 93** | **32, 70** |

| The hunt for a stop, lost at -100 and +100 ppm | `letterpress` | `core-2` | `core-3` |
|---|---|---|---|
| 3000 short frames at 8 and at 11 ns | 0, 0 | 0, 0 | 0, 0 |
| 3000 short frames at 13.5 ns | 25, 59 | 20, 51 | 28, 58 |
| 300 long frames at 13 ns, five timings of the host | 6 to 12, 15 to 23 | 5 to 11, 15 to 22 | 6 to 12, 13 to 28 |

The two fixed frames of `tenbase_lost` at 11 ns are still lost at their place, and told 3 ns later. With -200 ppm between the two clocks and 12 ns, `letterpress` lost 1 of 500.

**Late hits** are as before. A hit with up to 0.866 us left gets 65534 and no new try, one with 0.871 us or more left gets a new try. Up to 0.40 us after the end of a frame a signal still gives 65534, 18 frames in each seed.

**The stop after a hit** takes at most 9.5 us near the start of a frame, and at most 7.2 us in its last 8 us.

## The program with the mistake

Seed `letterpress`, 129 tests: 87 send, and all of them fail by the wrong check sequence. 42 only listen: 40 pass, and the two others, `tenbase_heard` at 13.5 ns and +100 ppm and the cut in the last bit, fail as they do without the mistake.

## On the gates

`tenbase_gates` and `tenbase_gates_ring`, Icarus, seed `letterpress`, program dd9f2d7, on the repaired layout: 2 of 2 tests, 7 of 7 checks. The netlist has the sha1 `2f6a56cfd3bdf7e2e747f9b18ccd6eabf52b3afc`. All gate runs of the versions before were on the old netlist, `b3b2afbff64fa299c31cfbe2df8202fcaddeba01`. dd9f2d7 did not run on that one.

# Final state: program dd9f2d7 with its sheet, works in part

| Point | Result with three seeds |
|---|---|
| 1 frames sent, 2 end, 3 gap, 4 link pulses | works |
| 5 a frame is heard | **in part**: 10 ns without a loss in 6000 frames, 11 ns loses 1 of 6000, the 13.5 ns that are asked lose 27 to 39 of 1000 at -100 ppm and 70 to 93 at +100 ppm |
| 6 told | **in part**: a frame that is cut inside of its last bit is told in 90 or 91 of 96 cases, with the right bytes. All else that is bad is refused |
| 7 after anything bad, 8 filter, 9 link state | works |
| 10 together, 11 many, 12 carrier sense | works |
| 13 collision | **in part**: no hit is told as a success any more. A hit with less than about 0.87 us left, or up to 0.4 us after the end, gets 65534 and no new try |
| 14 full duplex, 15 bursts, 16 exchanged pair | works |

**A limit for the sheet, not a fault of the program.** Point 12 gives the chip 1000 ns to know of a signal. If one begins inside of them and is over before the first edge, the chip can take it for a hit: it sends the preamble and the jam, and tries once more. This came 12 times in the 4560 frames of "before" and "gap", with signals of 0.4 and 0.6 us that ended up to 0.23 us before the first edge, one more try each. No frame was lost and no answer was wrong. The first verdict above keeps them as failures.

**The sheet against this verdict.** What is missing or too narrow:

1. The new try for a signal that is over just before the first edge is not named.
2. At 12 ns and +100 ppm the losses are 0 to 3 of 1000, the sheet says 1 to 3.
3. At 13.5 ns and +100 ppm they are 70 to 93 of 1000, the sheet says 75 to 93.
4. With 16.668 ns of skew and +100 ppm 4 to 7 of 128 frames are lost, the sheet says 3 to 6.
5. The 2 of 6000 frames lost at 11 ns are those of 7a3bd00. This program lost 1 of 6000.
6. 65534 comes for hits with up to 0.866 us left, the sheet says about 0.86. About 0.87 is nearer.

Not tested here: gaps between received frames below 0.5 us, where the sheet says 300 ns.
