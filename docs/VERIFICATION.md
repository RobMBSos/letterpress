# How Letterpress was checked

The chip has one property that makes it hard to check: it has no list of protocols. Its user draws them. So the tests do not only ask whether UART works. They ask whether any alphabet is said and heard as the manual says.

## Eight judges

**1. A golden model written from the manual.** `model/letterpress.py` was written only from `docs/ISA.md`, by another AI model than the RTL, and without access to the RTL. Four numbers of clocks at the top of the file were measured on the chip later, see [the same pins, twice](#the-same-pins-twice). Every open question of the manual is kept in `model/QUESTIONS.md` with its answer. These tests compare the two on random input:

| Test | What is random | What is compared |
|---|---|---|
| `random_threads` | Four programs at once, data, pin changes | The whole data memory |
| `random_voices` | Alphabets, tables, commands, with echo | Every result: data, bad flag, last letter, bit count |
| `random_ears` | Alphabets, shaken edges, wrong ticks, with and without tracking | Every result of HUNT, SYNC and READ |
| `random_ticks` | Ticks from a clock wire of any shape, breaks of both kinds, alphabets, commands, going on after a break | Both wires and their drivers at every edge of that clock, every result, the CRC and the break flag |
| `model_peer` | Data and clock offset up to 1 % | The chip on one side and the model on the other, four protocols at once, both ways |

**2. Devices written from the standards.** `test/standards.py` describes 10BASE-T, USB low speed, I2C, CAN, JTAG, SWD, 1-Wire, PS/2 and the WS2812 strip, and imports nothing of ours. It checks every edge time, check sum and bit order. `test/links.py` puts those devices at the other end of the wires: clock error, shaken edges, clock stretching, wrong addresses and damaged frames. `test/test_standards.py` damages good signals one by one and expects each to be refused, so the judge is judged too. `test/learned.py` holds the tests of the six protocols that the chip learned after its first layout: CAN nodes with clocks off by 0.3 %, thermometers with the slowest and fastest times of the data sheet, wrong parities and wrong check sums.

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

**7. Decoders that are not ours.** The six judges above were all written for this chip, by the same people and the same AI models. The protocol decoders of the sigrok project were not. They are free software that engineers use every day to read real wires on a logic analyser. With `TAPES=yes` the test bench keeps what the 24 pins of the chip did at every clock, and `test/outside.py` gives each tape to `sigrok-cli`. The decoder has to print exactly what the test asked the chip to say: every byte, address, acknowledge, identifier and check sum. Nothing of ours takes part in the reading. `tools/judge.sh` runs both steps.

| Protocol | Decoder | What it has to print |
|---|---|---|
| UART | `uart` | Every byte |
| I2C, both roles | `i2c` | Start, address and direction, every byte with its acknowledge, repeated start, stop |
| SPI, both roles, four modes | `spi` | Every word in both directions |
| USB low speed, host and device | `usb_signalling`, `usb_packet` | Token with address and endpoint, data packet with every byte, handshake. A wrong check sum or sync adds a line |
| CAN, 500 kb/s and 1 Mb/s | `can` | Identifier, short and long, kind of frame, length, every byte, check sum, acknowledge. A wrong check sum or a broken end of frame adds a warning |
| JTAG | `jtag` | Every bit that went in and came out of both registers |
| SWD | `swd` | Line reset, the switch from JTAG, every request, answer, word and wrong parity |
| 1-Wire | `onewire_link`, `onewire_network` | Reset and presence, the command, every byte. A slot outside the times of the bus adds a warning |
| PS/2 | `ps2` | Every byte of the keyboard, and the one with a wrong parity |
| WS2812 strip | `rgb_led_ws281x` | The colour of every lamp |
| Eight I2C memories | `i2c`, `eeprom24xx` | Every write and read as a memory of the 24 series sees it, with the three address pins, the pointer and the bytes. A write past the end of a page adds a warning |

In one run they agree on 67 of 67 readings, on 56 tapes. 10BASE-T has no decoder there, so it stays with the first six judges.

Nine of the [twelve later protocols](#twelve-more-protocols) have a decoder too. There one run agrees on 43 of 43 readings, on 41 tapes:

| Protocol | Decoder | What it has to print |
|---|---|---|
| S/PDIF | `spdif` | Every preamble, sample, status bit and parity bit of the second block and after |
| HDMI-CEC | `cec` | Every byte, its acknowledge, and the whole message |
| MDIO | `mdio` | Read or write, both addresses, the word, and a frame without an answer |
| LIN | `uart`, `lin` | Break, sync, identifier with its parity, every byte, the check sum |
| NEC infrared | `ir_nec` | Address, command, their inverted bytes, the repeat code |
| DMX512 | `dmx512` | Every slot |
| DALI | `dali` | The two bytes that the chip sends. The answer is judged by our own device |
| Modbus RTU | `uart`, `modbus` | The answer of the chip, field by field |
| USB Power Delivery | `usb_power_delivery` | Preamble, start, header, objects, check sum, end |

DShot600, MIL-STD-1553B and ARINC 429 have no decoder there.

Where a decoder cannot follow, the tape says so and nothing is bent to fit:

- The strip decoder takes the first falling edge it sees as the end of a bit. The wire of the chip is high before the pause that starts a picture, so the tape begins inside that pause.
- The CAN decoder expects data bytes after the length of a remote frame, which has none. After the length of a remote frame nothing more is compared.
- The PS/2 decoder reads the keyboard only. The command that the chip sends to the keyboard is judged by our own device.
- The CAN decoder looks at 80 % of a bit, as controllers at these rates do. Its own default is 70 %, see below.

**8. A sealed round.** The seeds of all tests above were ours. In the sealed round a public random number, which did not exist when the files were published, draws 256 line codes that nobody chose. The chip gets each one as an alphabet and has to say it tick by tick and hear it from a far end with its own clock. [SEALED.md](SEALED.md) has the rules, the rehearsals and the result. `tools/sealed.sh` runs it with any seed.

All chip tests use the pins only. The same files run on the RTL and on the gates of the layout. There every flip-flop, latch and memory word starts at a random value, so no test can pass by depending on how the chip wakes up. The gates simulate about a hundred times slower, so there each test runs once. All 32 pass on the gates of the [repaired layout](#slow-edges-and-heavy-loads-in-the-layout).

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
| sigrok CAN decoder | **At 1 Mb/s the chip acknowledged late.** Its dominant bit began 0.53 to 0.62 of a bit after the slot. The decoder looks at 70 % of a bit by default, and in one frame it saw no acknowledge. Our own nodes look at 81 % and had never noticed. The program now asks for the acknowledge two instructions earlier, see the margins |
| sigrok SWD decoder | Our test wrote a random word to CTRL/STAT. Half of those words switch on overrun detection, and then a data phase follows a WAIT answer too. Our debug port from the standard did not know that rule. The test now keeps that bit off, and the limit is listed below |
| Rehearsal of the sealed round | An alphabet that compares only two ticks of a cell lets the ear follow the wire one cell early. 13 of 100 drawn protocols were not heard. The chip does what the manual says. The manual now gives the rule for the alphabet: three compared ticks |
| Recorder program, written after the layout | With letters of one tick and a tick on every clock, the chip leaves out one tick between two reads that follow each other. The model does not. The manual had the rule that a letter lasts two clocks only for saying, and now has it for hearing too. The recorder takes one sample in two clocks, and there no sample is lost: every edge of eight records, about 670 in each, sits within one sample of the wire |
| Gate level run | The test bench joined power pins that the netlist of this process does not have |
| Gate level run | The test bench left the registers unknown at power-up, which no chip does. It now starts them at real values |
| CAN receiver on the gates | The same for the memories: a test read words that nobody had written yet. The memories now wake up with random words, and the tests run again with them |
| `random_ticks` on the gates of a newer layout | 26 differences in one voice, and none of them from the chip. The cell models of the process have no delay, so the data of a flip-flop could change in the same instant as its clock. Then the order of events in the simulator decided which bit it took. In the gate run every flip-flop and latch now has a delay of 0.1 ns, and the same netlist passes with the same seed |

One comparison was itself wrong. `random_ears` first counted a difference when a result had been replaced by a newer one in the moment of reading. The manual allows both answers there, so the rule now checks for that case alone.

## Margins

In the model, 1,514 byte frames of 10BASE-T with every edge moved at random:

| Edges moved by up to | Frames received |
|---|---|
| 12 ns | 400 of 400 |
| 13.5 ns | 397 of 400 |
| 15 ns | 360 of 400 |

USB low speed takes every packet with edges moved by up to 120 ns, in 40 of 40 trials.

The CAN acknowledge, measured on the pin of the chip from the tapes. The sender's clock is off by 0.3 % and the transceiver takes 60 ns each way at 1 Mb/s and 120 ns at 500 kb/s. 0 is the start of the acknowledge slot, in the frames that the chip acknowledges alone, three to nine frames for each number:

| Rate | Before | Now |
|---|---|---|
| 500 kb/s | 0.04 to 0.06 of a bit | -0.05 to 0.03 of a bit |
| 1 Mb/s | 0.53 to 0.62 of a bit | 0.32 to 0.50 of a bit |

The ear decides between 75 % and 100 % of a bit, and the instructions between the two threads take about 18 clocks, which is 0.3 of a bit at 1 Mb/s. The acknowledge lasts 0.94 of a bit, so its end reaches into the delimiter that follows. A sender that looks at 75 % of a bit or later reads both correctly.

### Drawn codes on bad wires

After the first layout we improved only the words loaded into the chip: the alphabet and the program that `tools/teach.py` makes from a drawing. No line of Verilog changed. The codes are drawn as in the sealed round, by five seeds that were made after the program was final, but the wires are worse. Old and new heard the same ones, on the RTL, with 1,500 good frames in each row:

| Clock off by up to | Edges moved by up to | Lost before | Lost now |
|---|---|---|---|
| 0.5 % | 0.8 tick | 70 | 0 |
| 0.5 % | 1 tick | 188 | 2 |
| 0.5 % | 1.3 ticks | 699 | 58 |
| 2 % | 0.6 tick | 12 | 1 |
| 4 % | 0.25 tick | 5 | 0 |
| 6 % | 0.25 tick | 82 | 2 |
| All 9,000 frames | | 1,056 | 63 |

**One wrong frame was reported as good**, in the third row. Before there was none. The new listener accepts more wrong ticks in a letter, and a check sum of 8 to 16 bits cannot stop every wrong frame.

The new listener cuts every letter into 15 or 16 ticks, where the drawings have 8 to 16. Ticks in the middle of a cell count double, those at its ends less or not at all. While it reads data it compares only the two data letters. It times the first 16 bits of a frame and picks one of seven rates. The program has 68 to 80 words with its loader, 42 to 54 before.

```sh
python3 tools/relay.py score --run mine   # percent of good frames lost, a wrong one counts as ten
python3 tools/relay.py check              # normal wires, wrong drawings, and wires without a good frame
```

`score` always draws the same 360 protocols. It gives 0.556, and 11.944 with the old file (`git show f17029d:tools/teach.py`). The authors of the program could see that set, so the table is the fairer test: 0.81 and 11.73 by the same count. Its seeds are `fresh-7981a67103aff77b`, `fresh-d82f6be8179b617e`, `fresh-f419df91b73e08af`, `fresh-b97a14ed02c6fe31` and `fresh-21d8e0d039f1c5d2`, each measured with `measure(seed, 100, teach)` in `tools/relay.py`, where `teach` is the path of the file.

Earlier improvements sometimes reported a good frame where there was only a spike, noise or a cut frame. None was kept, and `check` now looks for that. This program passes. The [sealed round](SEALED.md) ran with the listener in `test/sealed.py`, not with this one.

### Two alphabets on the same bad wire

The [page](https://robmbsos.github.io/letterpress/play.html) has a button that looks for stronger letters. This test starts it with the 0 and 1 of Manchester code and a flat start, and flips 5 of 100 ticks. **The start is ours.** Real 10BASE-T has no such letter.

![The same text over the same bad wire with two sets of letters. 14 of 18 bytes arrive with the first set, all 18 with the second](stronger.svg)

The page shows one throw of the dice. These are the first 200, in the order in which its button gives them. `node web/dice.mjs` repeats them in about a minute, with the chip of the page and nothing to install but Node.

| Letters | 0 and 1 differ in | Bytes right, of 3,600 | Refused | Accepted but wrong |
|---|---|---|---|---|
| Manchester, with our start | 12 ticks | 3,109 | 491 | 0 |
| Found by the page | 8 ticks | 3,523 | 74 | 3 |

A letter has 12 ticks here, six on each wire. The nearest letter is surely the right one while fewer than half of the ticks are wrong in which two letters differ. The 0 and 1 of Manchester differ in all 12, so alone they allow 5 wrong ticks. Our flat start is only 6 ticks from both, and that brings the limit for the three down to 2. The search makes the two closest letters as different as it can. The new letters all differ in 8, so the limit is 3, but 0 and 1 came closer. In each of the 3 wrong bytes one bit was taken for the other one, with 3 wrong ticks. A check sum would find that.

**This does not say that the new letters are better than 10BASE-T.** The search counts ticks and knows nothing else. Its letters have pulses of one tick, and their high and low do not balance, so they could not pass the transformer of an Ethernet port. The test shows one thing: for these three letters the page finds a set with a larger smallest distance, and the chip takes it without a new gate. The 10BASE-T program for the chip has no such start. It compares 8 of the 12 ticks and allows 3 wrong ones.

The same command also throws the dice for the letters that somebody draws in [the video](VIDEO.md), and fails if the first throw is not what the video shows, 13 and then 18 of 18 bytes:

| Letters | 0 and 1 differ in | Bytes right, of 3,600 | Refused | Accepted but wrong | Throws without a loss, of 200 |
|---|---|---|---|---|---|
| Drawn in the video | 14 of 16 ticks | 2,552 | 1,048 | 0 | 1 |
| Found from that drawing | 10 of 16 ticks | 3,577 | 22 | 1 | 178 |

### The picture of a wire

The recorder program keeps 14,080 samples of a pin, one every 33.3 ns. `tools/picture.py` reads from them the time of a bit and how much the edges shake. The chip records and the host counts.

- Test `recorder`: a wire that moves at any moment, not in step with the clock. Every edge of the record is within one sample of where the wire moved, counted from the first edge, so one lost or added sample would show.
- Test `wire_picture`: a wire of 500 kb/s with shaken edges, three records. Six runs read the bit time within 0.02 % and a shake of 10, 20 and 40 ns RMS as 10.2 to 14.6, 18.9 to 21.2 and 38.1 to 42.1.

The reading is a pair. A sampler adds up to one sample of error to every edge. If the wire drifts against our clock that error is spread evenly and can be taken away, which gives the low number. If the wire is locked to our clock it cannot, which gives the high number. With an ideal sampler, 700 stays and 40 trials each:

| True shake, RMS | Read on a drifting wire | Read on a locked wire |
|---|---|---|
| 0 ns | 0.0 to 3.2 | 0.0 |
| 5 ns | 0.0 to 11.1 | 0.0 to 16.9 |
| 10 ns | 8.5 to 14.9 | 2.6 to 17.3 |
| 20 ns | 18.1 to 23.8 | 18.2 to 23.7 |
| 40 ns | 37.7 to 45.9 | 37.7 to 45.4 |

So it measures from about 20 ns, which is 1 % of a bit at 500 kb/s. Below 10 ns it says nothing. It needs stays of one bit in the data, and it cannot see how fast an edge rises.

### Eight memories on two wires

One program of 110 words answers as eight I2C memories of 128 bytes, at the addresses 50 to 57 hex. Each has its own bytes and its own pointer, like eight 24C01 with different address pins. The clock is never held: at 400 kHz the next byte is found while the one before is on the wire.

- Test `memories`: a controller with the shortest times of the standard writes and reads all eight. The same pointer is written in all of them, with different bytes. Writes go round inside a page of 8, reads go round the end of the memory. Every answer is compared with eight memories written from the data sheet. At the end the host reads the whole data memory: the bytes of the eight, their pointers, and that no other word moved. It passes on the design and on the gate netlist of the layout.
- The sigrok decoder of 24xx memories reads the same wires. It prints every operation with its address pins, pointer and bytes, 154 lines in one run, all as asked.
- Other devices on the wires: one that answers, with bytes that look like the address of a memory, and a controller that sends on after nobody answered. The chip leaves both wires alone.
- Talk that is cut: a new start in the middle of an address, a stop in the middle of a written byte, a new start in the middle of a byte that is read, a stop where an answer is due. The cut byte is not written, and the next talk is answered as if nothing had happened.

**Does the test notice a wrong program?** `python3 model/memories.py damage` makes one bit of the program wrong, runs three conversations on the model, and does that for every bit. The program has 1,760 bits. The chip reads 1,485 of them, by the table of the manual. With one of those wrong, 1,423 programs are caught. The other 62:

| Programs | Why the test sees no difference |
|---|---|
| 16 | The bit is in a constant or a sum, and a shift throws it away afterwards, or it is above the tenth bit of an address |
| 18 | The operation gives the same result at that place: OR for exclusive OR where no bit is shared, a call for a jump, the other half of a result that is not used, an increment of a register that is loaded next |
| 6 | It turns on the check sum of `spell`, which I2C does not use |
| 6 | It says letter 2 or 4 for letter 0. An empty letter holds the wire low too |
| 9 | A branch lands a few words from its target. In every talk of the test the program then gets to the same place. We have no proof that it does in every possible talk |
| 5 | The instruction is only needed when the alphabet is above word 255 of the data memory |
| 2 | They rely on registers that are zero when a simulation starts. On silicon these would show |

The first run of this caught 1,455 of 1,617. It showed four things. The test had no other device on the wires. It never cut a talk. The program held the clock without need, and it asked twice whether an answer was broken. The test got those cases and the program lost nine words.

### The same pins, twice

`tools/five.sh` is a check that a visitor can run in less than a minute. It needs Node and Python and nothing else. The chip is the Verilog of `src/`, as `docs/play.html` holds it. A seed draws everything, so `tools/five.sh 4` is the same run for everybody.

1. The seed draws an alphabet that nobody chose: two to four cells of four to eight ticks, on one or two wires, at 6 to 16 clocks for a tick.
2. The chip says bytes with it and hears itself, on clean wires, on wires with 1 % of the ticks turned over, and with 4 %. Every edge is late by some clocks and the sender runs 0.5 % fast.
3. The chip sends one 10BASE-T frame from the seed. `test/standards.py` reads it by the rules of the standard, and the check sequence comes from zlib.
4. Four threads are started and fed at each of the four clocks of a turn. Their instructions move pins, so the pins show the clock in which each instruction ran.
5. Every pin of every clock goes to a file. `model/replay.py` gives the model the same input pins and compares.

What is compared: the wires at every clock, every letter that the chip judged with its number of wrong ticks, and every word that the host read. With the seeds 1 to 40 that is 71 million clocks, 199,478 letters, 394,399 words and 40 frames. Chip and model agree on all of them.

| Wires | Bytes said | Right | Refused | Wrong |
|---|---|---|---|---|
| Clean | 2,560 | 2,560 | 0 | 0 |
| 1 % of the ticks turned over | 15,887 | 15,538 | 348 | 1 |
| 4 % of the ticks turned over | 7,932 | 5,437 | 2,463 | 32 |

**The 33 wrong bytes are shown, not hidden.** These alphabets have no check sum. When the damage turns one letter into another one that the alphabet allows, no receiver can know. The report prints one such byte with its wires, tick by tick, as the chip said them and as they came back.

**Wear and doubt.** The chip reports the wear of a byte: the wrong ticks of its worst letter. The replay adds a number that the chip does not have. For each letter the model also knows how far the second nearest drawing was. Doubt is the gap between the two, for the least sure letter of a byte. In the 10 runs with wrong bytes, a program that refused by wear would have stopped all 33 at the cost of 1,147 of 1,702 right bytes. By doubt the cost is 732. Doubt separates better, and neither replaces a check sum.

**What the replay found.** The chip tests of judge 1 compare results, not clocks. The replay compares clocks, and the model was wrong in four places that the manual did not specify:

| Model | Chip | Seen as |
|---|---|---|
| A thread saw a result in the clock of its judgment | 2 clocks later | A mailbox flag one turn early, at 10 clocks for a tick |
| The first letter of a command was on the wire at once | 4 clocks later | A 10BASE-T frame 4 clocks early |
| A voice was idle with the end of its last letter | Busy for the lag of its echo and 4 clocks more | `wait voice` one or two turns early |
| The host port took a word in the clock of its last bit | Two flip-flops and a register later | Every word |

The manual has the first three now, in section 5. The model has them as four numbers at the top of the file, and its host port is replaced in the replay by one that follows `src/host.sv`. On these clocks the model no longer judges the chip: they were taken from it.

The eight memories ran again with the corrected model. The run with wrong programs then missed four more: all in the wait for the clock wire after a start. The controller of that test always made the shortest start that I2C allows, and with a command 4 clocks later the wait was never needed. Every other start of the test is now a slow one, of 4 us, and the numbers are as above again.

## Twelve more protocols

`tools/more` holds programs for twelve more protocols, written after the first layout, for the same Verilog. `test/more_a.py` and `test/more_b.py` test six each, through the pins.

**Who judges whom.** Two AI models wrote these files. GPT-6.3 Astra wrote the judges for S/PDIF, HDMI-CEC, MDIO, LIN, NEC and DShot600, and Claude Opus 5.6 the programs. For the other six it was the other way round. A judge knows only the standard. It makes signals with a clock error and shaken edges, reads what the chip says, and plays the other device. The judges came first, `check_judges_a.py` and `check_judges_b.py` test them on right and wrong signals, and the author of a program was not allowed to change them. The one for HDMI-CEC was changed later by its own author, to report a message that stops after a block nobody acknowledged. What is not independent: each author also wrote the bench that joins judge and chip.

| Protocol | What the program leaves out or leaves to the host |
|---|---|
| S/PDIF | Other rates than 48 kHz. The sender has the same channel status left and right. The receiver loses the last frame of a signal and needs up to half a millisecond to begin again. Both use the same memory, so one chip runs one of them |
| HDMI-CEC | Sending again after a failure, and the long pulse that reports a wrong bit |
| MDIO | Clause 45, and frames without a preamble |
| LIN | The classic check sum, which the identifiers 60 and 61 need, and sleep. The speed of the sync byte is not measured. Transceivers were tested with a delay of up to 6 us |
| NEC infrared | Addresses of 16 bits |
| DShot600 | The answer of the bidirectional variant |
| MIL-STD-1553B | Mode codes, broadcast, transfers between two terminals |
| ARINC 429 | The exact length of the gap between two words is not measured. The host packs the label |
| DMX512 | The meaning of the start code. The number of slots is set before |
| DALI | The role of a lamp, several controllers on one bus. The host chooses commands and repeats them |
| Modbus RTU | The role of the client. The responder knows function 03 and three exceptions, and no broadcast |
| USB Power Delivery | Messages to cables, resets. The host decides on power, numbers the messages and repeats them |

**Wrong programs.** `tools/more_mistakes.sh` puts mistakes into the programs on purpose and ends with an error if a test does not notice. A failure counts only if a judge or a comparison is the reason. Every program of the first six has at least one mistake, and the receivers of S/PDIF, NEC, LIN and HDMI-CEC have another one. In the second six the alphabet is damaged. The program for HDMI-CEC loses its checks one at a time, nine for listening and two for sending. The first version of the test did not notice when the check for a missing bit was gone, or the one for a start bit that is too long, and with some seeds the one for a start bit that is too short. The cases were too weak and are better now. No check in that program is without use. This was done in such detail for HDMI-CEC only.

**On the gates.** All twelve pass on the gate netlist of the repaired layout. These protocols are slow, so most tests are shorter there:

| Test on the gates | What it does not cover, and the RTL test does |
|---|---|
| S/PDIF | More than one block of 192 frames, inverted signals next to normal ones, cut signals |
| HDMI-CEC | Broadcast, two senders at once, a bus in use, more than one block, most kinds of damage |
| MDIO | PHYs with the longest and the shortest delay |
| LIN | The commander sending data and the responder taking good data. More than one byte of data. Silence, cut frames, collisions, wrong stop bits, identifiers and sync bytes |
| NEC infrared | A wrong sum, a hole in a code, the repeat code of the sender |
| DShot600 | 39 of 43 frames |
| ARINC 429 | At 12.5 kb/s the gap between two sent words, clock errors, short pulses and both wires high. At 100 kb/s nothing is left out |
| DALI | No answer from the lamp, and lamps with a slow or an exact clock. The clock of the lamp is fast there |
| Modbus RTU | At 19200 baud all but a parity error and a read. At 115200 a clock error of the client |
| MIL-STD-1553B | A clock error, and messages with 32 words |
| USB Power Delivery | A bit rate that is 10 percent too fast or too slow |
| DMX512 | Nothing, but see below |

The tests of the second six draw new values in every round, and some cases come only in a later one: the clock errors of MIL-STD-1553B, Modbus and USB Power Delivery, 32 words for MIL-STD-1553B, and a silent lamp or a damaged answer for DALI. So the RTL needs `SEEDS=5 tools/more_b.sh`, which GitHub runs. The gates had one round. A DMX512 packet has 8 to 24 slots in these tests, and all 513 with `FULL=yes tools/more_b.sh dmx512`, on the RTL only.

For the first six we also compared every state of all output pins between RTL and gates of the repaired layout, 12,693 states in one run with one seed. They are the same, and the gates are later by 0 to 100 ps, the delay that every flip-flop has there.

GitHub has two workflows for this. `test.yaml` runs both lists and the wrong programs in Verilator with every push. `gates.yaml` starts when a run of `gds` has made a netlist, looks for the buffers of the repair, and runs the shorter tests on it, also those of the five complete programs. It is not a part of `gds.yaml`, because Tiny Tapeout takes no project whose gds action fails. So a failure on the gates is red in the list of runs, under `gates`, and does not change the result of `gds`. **Both ran on GitHub for commit `4c8dfa6`, and all their jobs passed** (`test` run 52620424832, `gates` run 52659659166). That was before the repair of the layout, and `gates.yaml` had the twelve only. For the repaired layout, commit `f36271f`, all jobs passed too (`test` run 53204861607, `gates` run 53234111845). Before that, their commands ran in a container with the same Ubuntu, on our machine: both lists, and one test on the gates with a netlist that GitHub made.

HDMI-CEC, NEC and DALI on the gates do not start by themselves. They are the slowest: 87, 142 and 123 minutes on our machine, with up to five other runs beside them. By hand, with the number of a `gds` run, or here with a copy of its netlist in `test/gate_level_netlist.v`:

```sh
gh workflow run gates.yaml -f run=<number> -f tests=cec_initiator     # or nec_both, dali, short
GATES=yes tools/more_a.sh cec_initiator
GATES=yes tools/more_a.sh nec_both
GATES=yes tools/more_b.sh dali
```

## Ten drawn protocols

`tools/drawn` holds programs for ten protocols that a public random number drew from a pool of 36. Five work and five work in part, after one round of corrections. [DRAWN.md](DRAWN.md#the-result) has the rules, the first and the final result, and what is missing. Here is only how they are checked.

- **Three judges.** A sheet from the standard says what has to hold, before the program exists. A model written from the same sheet reads the pins or plays the other side. The sigrok decoder reads the pins too, where it can.
- **Two benches.** `test/drawn_round/bench_astra.py` tests five programs and `bench_opus.py` the other five, each by the author of the models, who did not see the programs. `tools/drawn_astra.sh` and `tools/drawn_opus.sh` run them.
- **The models are tested as well.** `check_models_astra.py` and `check_models_opus.py` give them right signals at the ends of the tolerance and wrong ones.
- **Wrong programs.** With `WRONG=yes` each program has a mistake, and the bench ends with an error if it does not notice.

GitHub runs all of this with every push, in `drawn.yaml`, on the Verilog with one seed.

## Slow edges and heavy loads in the layout

The first layout ([run 52940983451](https://github.com/RobMBSos/letterpress/actions/runs/52940983451)) had two kinds of warnings: slow edges, and too much load at the memories. We repaired the second kind, after the 18 protocols and the first complete programs. No Verilog file changed. `git diff 9ddc23c -- src` shows one more step for the layout in `src/config.json`, and nothing else.

| | First layout | After the repair |
|---|---|---|
| Nets with more load than allowed, slow, typical, fast corner | 12, 13, 13 | **0, 0, 0** |
| Highest load at an output of a memory, 64 fF allowed | 115.82 fF | **40.93 fF** |
| Slowest edge at an input of a memory, slow corner, 0.595 ns allowed | 0.69 ns | **0.293 ns** |
| Edges over our own limit of 0.8 ns, slow, typical, fast corner | 2,199, 128, 0 | 2,262, 70, 0 |
| Setup slack, worst corner | 0.487 ns | 0.453 ns |
| Hold slack, worst corner | 0.059 ns | 0.096 ns |
| Standard cells, without filler | 49,694 | 49,732 |
| Errors of routing, antennas, LVS | 0 | 0 |
| Overlaps that Magic counts | 52 | 56 |

- **The repair.** A step after the global routing ([sram_buffers.tcl](../sram_buffers.tcl)) puts in 30 buffers: 20 at outputs of the memories, 2 at inputs, and 8 before registers that had little hold slack. The places were chosen from the results of the first layout. Before, the timing tool had to extrapolate at the memories, outside the tables of their library. Now all loads are inside.
- **What stays: slow edges.** All 2,262 in the slow corner break the limit of 0.8 ns that we set ourselves. The cells allow 2.5 ns. The median is 0.91 ns and the worst 1.87 ns. That is no better than before. No path misses its time.
- **The logic is the same.** A script took the 30 buffers, the filler and the antenna cells out of both netlists, and the rest was identical, cell by cell and wire by wire. That is a comparison of the structure and no formal proof. The tests ran again on the new gates, see below.
- **Where it was built.** Here, with the versions of the Tiny Tapeout action: LibreLane 3.1.0 and its process kit. The numbers are in [metrics.csv](metrics.csv). All ten checks of the official precheck pass. Then GitHub built the same layout from commit `f36271f` ([run 53204861603](https://github.com/RobMBSos/letterpress/actions/runs/53204861603)). The netlist is the same file, the wiring differs in the line with the date, and the shapes in the GDS differ in nothing but the dates of its records. So anybody can build it again. The workflow `gds` does it with every push.
- **If a name does not fit** after a change of the Verilog, the step leaves the layout as it is, with a warning only. So `gates.yaml` looks for the 30 buffers in the netlist of every `gds` run and is red if they are missing.

**The gates.** All gate tests ran again on 1 January 2027, on the netlist of the repaired layout. Its file has the sha1 `2f6a56cfd3bdf7e2e747f9b18ccd6eabf52b3afc`. None failed. These are the results here:

| Test on the gates | Result on the repaired layout |
|---|---|
| The chip tests | 32 of 32 |
| [Twelve more protocols](#twelve-more-protocols), the shorter tests | All twelve pass |
| Their pins, the first six | 12,693 states, the same as on the Verilog, 0 to 100 ps later |
| [Ten drawn protocols](#ten-drawn-protocols), a much shorter test | All ten pass. For `lpc` none of the 8 checks of its output times held, as on the Verilog. The bench tells that and does not count it, see [DRAWN.md](DRAWN.md#the-result) |
| UART, SPI, and three at once, the short part | 17 of 17, 16 of 16 and 10 of 10 checks |
| I2C and USB low speed, the short part | 1 of 1 and 2 of 2 tests |
| 10BASE-T, the short part | 2 of 2 tests, 7 of 7 checks |
| Drawn codes on bad wires, a sample of 23 | The same records as on the Verilog. 20 wires have good frames, and 60 of 60 were heard. The other three have none, only spikes, noise or cut frames, and nothing there was reported as good |

GitHub ran most of them again on the netlist that it built, and all passed. Run [53204861603](https://github.com/RobMBSos/letterpress/actions/runs/53204861603) has the 32 chip tests. Run [53234111845](https://github.com/RobMBSos/letterpress/actions/runs/53234111845) has nine of the twelve protocols, the short parts of the five main protocols and of the three at once, and the look for the 30 buffers. Only here ran HDMI-CEC, NEC and DALI, the comparison of the pins, the ten drawn protocols, and the sample on bad wires.

Results on gates that are older than this day are from netlists before the repair, and they stay where they were written. The netlist of the first layout has the sha1 `b3b2afbff64fa299c31cfbe2df8202fcaddeba01`. The sealed round and the test with unknown wires have no part for the gates, so they did not run on either.

## The five main protocols, complete

`tools/core` holds complete programs for UART, SPI, I2C, USB low speed and 10BASE-T. [CORE.md](CORE.md) has what each one does, its first and last verdict and its limits. Here is only how they are checked.

- **A sheet and a model first.** The sheet says from the standard what has to hold. The model of the far end makes and reads signals. Both are older than the program.
- **The bench by the same author.** It uses a program only as its host note says. It was committed before its first run, and the first verdict stays in the file of the bench.
- **Three seeds** on the Verilog, and a short part on the gates of the layout.
- **sigrok** reads the pins for all but 10BASE-T, for which it has no decoder.
- **Programs with a mistake** have to be refused.
- **Three at once.** UART, SPI and I2C run together, and each is judged by its own judge. A program with a mistake is refused, and the other two still hold.

10BASE-T has three points that hold only in part, and one of them is a number of the standard: edges moved by 13.5 ns. [CORE.md](CORE.md#10base-t) has the numbers. After the verdict on its third correction a repeat with another seed still found a fault, a collision that was told as a success. Three seeds are few. That is why the fourth correction was judged with a new test for it, and again with a fourth seed.

These tests found faults that the small tests could not see. Two in the flow control of the UART came out only when three protocols shared the port of the host. The judges had errors too. All are named in the files of the benches.

GitHub runs them with one seed in `core.yaml`. In its [first run](https://github.com/RobMBSos/letterpress/actions/runs/53204861489) 10 of 11 jobs were green. The job of the three at once was red although all its tests passed: our script took a line that only tells a measured speed, "NOT all keep up", for a failure. The script is repaired.

## What is not covered

- **Nothing here has run on a chip.** No protocol, old or new, has run on a real board or with a real device. An FPGA board with the design or the finished chip could show that. Neither has been tried.
- The gate simulation of the twelve later protocols has the same limit as the one of all other tests: 0.1 ns in the storage cells, no delay in other gates and none in the wires. It shows that the logic is right, not that it is fast enough. When two outputs change together, it cannot show whether a very short pulse comes between them. The bench looks at the wires when all changes of an instant are done.
- The twelve programs speak the parts of their standards that are listed [above](#twelve-more-protocols), and no more. No one certified them.
- Of the ten drawn protocols five work in part only, and the gates ran a much shorter test of each. The one of `graycode` was complete only after this list was first published. [DRAWN.md](DRAWN.md#the-result) lists what is missing.

- Metastability is not simulated. Every input passes two flip-flops.
- Simulation uses no analog levels. The line driver, the pull-ups and the transformer are outside.
- The proofs cover the thread core, the voice and the matcher each on its own. The host port, the memories and the pin selection are only tested. The table of the speller is taken as any table that does not change while it is in use.
- UART and I2C have no check sum, so noise on them can look like data. The chip reports a bad stop bit and the wear of each letter.
- CAN at 1 Mb/s: the acknowledge can begin half a bit into its slot. A sender that looks earlier than 75 % of a bit, or a bus with slow transceivers, may miss it. At 500 kb/s it begins at the slot.
- SWD: the program has no overrun detection. With that bit of CTRL/STAT on, a data phase follows WAIT and FAULT, and the program does not send it.
- The gate run does not have the timing of the layout. Every flip-flop and latch has the same delay of 0.1 ns, which is assumed, and all other gates have none. The timing is checked by the analysis of the layout tool, see judge 4.
- Drawn codes on bad wires: on the gates only a small sample ran. It gave the same records as the RTL and heard 60 of 60 good frames, which does not measure the losses. No good frame in the table had spikes or noise.
- That listener keeps the rate of one frame until it has timed the first 16 bits of the next. Senders with different clocks that take turns on one wire are not tested. It also changes the rate during a read, where the manual asks for an idle voice.
- The same pins, twice: the chip there is the RTL in Verilator, not the gates, and the wires are damaged by a program, not by a cable.
- The eight memories take a write at once. A real memory is silent for some milliseconds after one. The run with wrong programs is on the model, not on the gates.
- Hearing letters of one tick with a tick on every clock: the chip and the model differ, see above. The manual rules the case out.
- The small 10BASE-T program in `tools/programs.py` has no link pulses and no collision handling. The complete one has both, with the limits in [CORE.md](CORE.md#10base-t).
- The complete programs: no other set than UART, SPI and I2C controllers was tried at the same time, and no real host.
- The voltage drop is not measured. The connection of the power is. OpenROAD finds every shape of VGND connected, and no shape of VPWR left alone. It stops at VPWR with 18 marks, nine for each memory, where a stripe joins the two supply pins of the memory, `VDD!` and `VDDARRAY!`. Both belong to VPWR. The official memory example stops in the same place. LVS has no differences. The metrics file of the flow says 116 marks: it counts them before the stripes over the memories are drawn, and never again. The 56 overlaps that Magic counts lie at the same places, and the memory example has 28 of them. Before the repair there were 52. The stripes are the same nine, but Magic cuts one more of them in two.
