# How Letterpress was checked

The chip has one property that makes it hard to check: it has no list of protocols. Its user draws them. So the tests do not only ask whether UART works. They ask whether any alphabet is said and heard as the manual says.

## Six judges

**1. A golden model written from the manual.** `model/letterpress.py` was written only from `docs/ISA.md`, by another AI model than the RTL, and without access to the RTL. Every open question of the manual is kept in `model/QUESTIONS.md` with its answer. These tests compare the two on random input:

| Test | What is random | What is compared |
|---|---|---|
| `random_threads` | Four programs at once, data, pin changes | The whole data memory |
| `random_voices` | Alphabets, tables, commands, with echo | Every result: data, bad flag, last letter, bit count |
| `random_ears` | Alphabets, shaken edges, wrong ticks, with and without tracking | Every result of HUNT, SYNC and READ |
| `random_ticks` | Ticks from a clock wire of any shape, breaks of both kinds, alphabets, commands, going on after a break | Both wires and their drivers at every edge of that clock, every result, the CRC and the break flag |
| `model_peer` | Data and clock offset up to 1 % | The chip on one side and the model on the other, four protocols at once, both ways |

**2. Devices written from the standards.** `test/standards.py` describes 10BASE-T, USB low speed, I2C, CAN, JTAG, SWD, 1-Wire, PS/2 and the WS2812 strip, and imports nothing of ours. It checks every edge time, check sum and bit order. `test/links.py` puts those devices at the other end of the wires: clock error, shaken edges, clock stretching, wrong addresses and damaged frames. `test/test_standards.py` damages good signals one by one and expects each to be refused, so the judge is judged too. `test/learned.py` holds the tests of the six protocols that the chip learned after its layout was finished: CAN nodes with clocks off by 0.3 %, thermometers with the slowest and fastest times of the data sheet, wrong parities and wrong check sums.

**3. Directed tests.** The host port, every instruction, every wait that could last for ever, four protocols at once, and the SPI roles in their four modes.

**4. The factory flow.** The layout is checked for timing at three corners after extraction, for the factory rules with the official precheck, and against its own netlist (LVS).

**5. Signals that arrive damaged.** `test/damage.py` puts spikes, bursts of noise, silences and cuts at random places of good signals of 10BASE-T, USB and CAN. Two promises are checked. What the chip reports as good is exactly what was sent, and the next clean frame comes in. On USB, the host also has to stay silent after a damaged packet, and the device after a damaged token or one for another address.

**6. Proofs.** `fv/run.sh` proves these statements about the files in `src/` with the open tools SymbiYosys and Yices. A test shows that something works for the cases it tried. A proof covers every case, for any length of time.

| Proof | Statement |
|---|---|
| `core` | **No thread can disturb another one.** Two chips run different programs in the other three threads, with other data and other answers of their voices. The fourth thread does exactly the same in both, on every clock. Proved for each of the four. What threads share on purpose is outside: the flags, the data memory and the pins |
| `hear` nearest | For every alphabet, window and mask, the matcher reports the nearest audible letter and its exact distance. On a tie it is the lowest number |
| `hear` margin | If two letters differ in more than twice as many ticks as are wrong, the letter that was sent is the one reported. Proved for letters of up to 8 ticks |
| `voice` | Reset, abort and break let go of both wires on the next clock. A letter lasts exactly the ticks it was given. An idle voice does not move its wires. No counter goes below zero. Every said letter is judged by its own end |

Two of the jobs have to fail, and do: a thread core with a planted fault, and a voice whose program breaks the rule about aborts. Others show that the conditions of a proof leave room for real work.

All chip tests use the pins only. The same files run on the RTL and on the gates of the layout. There every flip-flop, latch and memory word starts at a random value, so no test can pass by depending on how the chip wakes up. The gates simulate about a hundred times slower, so there each test runs once. All 29 pass on the gates of the layout, in about 90 minutes of simulation.

## What each judge found

A test that never failed proves little. These errors were in the chip or in the manual, and are fixed.

| Found by | Error |
|---|---|
| `random_threads` | The manual did not say who wins when a load with increment writes its own address register |
| `random_voices` | The default delay for hearing an echo was one tick late |
| `random_voices` | After a bad echoed letter the voice still took its bit |
| `random_voices` | A bad echo of SAY did not stop the command |
| `random_voices` | The status word showed the bad flag of a result that had already been read |
| `random_ears` | A result that arrived in the clock in which the last one was taken was lost |
| `random_ears` | The model kept an old candidate letter after HUNT |
| `random_ears` | The chip and the model disagreed on the first letter of SYNC. The chip was right, and the manual now says so |
| `random_ticks` | The manual did not say that READ needs a HUNT first. Without one the chip judges on the next tick and the model waited for a whole letter |
| `random_ticks` | After a bad echo the model stopped in the middle of a letter. The chip finishes it, and the manual now says so |
| `random_ticks` | With a clock from a wire, an echo that follows another command needs 12 clocks to the next edge. The manual now gives the number |
| USB device from the standard | **A packet whose last six bits are ones needs a stuffed zero before its end. The chip and the model both left it out.** Two sides written from one manual share its omissions. Only the third one, written from the standard, could see it |
| USB device from the standard | Good packets with edges shaken by 80 ns were refused |
| Ethernet transmitter from the standard | Frames with edges shaken by more than 8 ns were lost. This led to calm tracking |
| Proof of the voice | **An echo asked too soon after an abort could be judged by the end of a letter from before it.** It needs a lag above 3, or a break on a voice that makes its own ticks. No program of ours does that. The chip stays as it is and the manual now gives the number of clocks to wait |
| Proof of the voice | The same can happen if the lag is raised right after a letter. The manual now says when words 49 and 53 may change |
| Damaged signals | The USB host program acknowledged a packet with a wrong check sum. It now stays silent and reports it, and it no longer waits for ever for a device that does not answer |
| Damaged signals | The USB device program answered every address and did not look at the check sum of the token. It now answers only its own |
| Damaged signals | The CAN receiver waited for ever after a frame with a wrong check sum whose next bit was damaged too. The program now looks at every result before it waits for the next one |
| Gate level run | The test bench joined power pins that the netlist of this process does not have |
| Gate level run | The test bench left the registers unknown at power-up, which no chip does. It now starts them at real values |
| CAN receiver on the gates | The same for the memories: a test read words that nobody had written yet. The memories now wake up with random words, and the tests run again with them |

One comparison was itself wrong. `random_ears` first counted a difference when a result had been replaced by a newer one in the moment of reading. The manual allows both answers there, so the rule now checks for that case alone.

## Margins

In the model, 1,514 byte frames of 10BASE-T with every edge moved at random:

| Edges moved by up to | Frames received |
|---|---|
| 12 ns | 400 of 400 |
| 13.5 ns | 397 of 400 |
| 15 ns | 360 of 400 |

USB low speed takes every packet with edges moved by up to 120 ns, in 40 of 40 trials.

## What is not covered

- Metastability is not simulated. Every input passes two flip-flops.
- Simulation uses no analog levels. The line driver, the pull-ups and the transformer are outside.
- The proofs cover the thread core, the voice and the matcher each on its own. The host port, the memories and the pin selection are only tested. The table of the speller is taken as any table that does not change while it is in use.
- UART and I2C have no check sum, so noise on them can look like data. The chip reports a bad stop bit and the wear of each letter.
- 10BASE-T receives in one direction for each voice. There are no link pulses and no collision handling.
- The voltage drop is not measured. The connection of the power is. OpenROAD finds every shape of VGND connected, and no shape of VPWR left alone. It stops at VPWR with 18 marks, nine for each memory, where a stripe joins the two supply pins of the memory, `VDD!` and `VDDARRAY!`. Both belong to VPWR. The official memory example stops in the same place. LVS has no differences.
