# Letterpress: a protocol chip that you teach an alphabet

Status of every number: **[M]** measured by me on a working RTL prototype (Icarus simulation, Yosys, SymbiYosys, two LibreLane runs), **[E]** estimate, **[R]** read in another project's own text and not re-run, **[?]** from memory, not checked today.

## 1. The field

I fetched about 490 READMEs found by GitHub search and read the documents of 14 projects in depth. I did not read all their code, so "I did not find it" is not "it does not exist".

**Prior art outside the contest**
- RP2040 and RP2350 PIO [?]: 2 or 3 blocks of 4 state machines, 32 shared instructions per block, exact pin timing by instruction delay. No line coding, no CRC, no clock recovery in hardware. (The [RP2350 page](https://www.raspberrypi.com/products/rp2350/) returned 403 to me.)
- TI PRU [?]: 200 MHz RISC cores, 5 ns per instruction, industrial Ethernet by firmware plus fixed assist blocks. (The manual gave no readable text.)

**Public contest entries** [R] (github.com/ in front of each)

| Entry | What it already does |
|---|---|
| [kdp1965/ihp-um-janestreet-prism](https://github.com/kdp1965/ihp-um-janestreet-prism) (Ken Pettit) | RISC-V plus a loadable 32 state machine, CRC, FIFOs, Manchester recovery. USB low speed, 10BASE-T both ways, CAN, VGA. 8x4 layout |
| [parthDOOM/escapement](https://github.com/parthDOOM/escapement) | 4 thread barrel, timed event queues, "never late" proved for every program, 91 programs, held-out round, FPGA, 64.8% utilisation, 50 MHz |
| [MarcosAsh/protocol-emulator](https://github.com/MarcosAsh/protocol-emulator) | Deadline register, a timing certificate checked on the chip before start, Hardcaml, 66.7% utilisation, 48 MHz |
| [thomasgilbert481/tt_um_loom](https://github.com/thomasgilbert481/tt_um_loom) | 4 thread barrel, 26 programs, mutation tests, lockstep model, 50 MHz typical, about 43 MHz slow corner |
| [jeddfadhley/protocol-emulator-asic](https://github.com/jeddfadhley/protocol-emulator-asic) | 3 engines, 67 of 68 sigrok decoders written by blind agents, non-interference proof |
| [JessicaTemplet/td-ut-protocol-emulator](https://github.com/JessicaTemplet/td-ut-protocol-emulator) | Two engines, the same program can drive a wire or check a live one |
| [pragyaangaur/linecraft](https://github.com/pragyaangaur/linecraft) | **16 state line code table used in both directions, round trip proved** |
| [AKLN0401/Nuntius](https://github.com/AKLN0401/Nuntius) | Loadable encoding tables proved for 7 codes, random draw of protocols after freeze, 60 MHz |
| [Sashwath-s/ttihp-pinwheel](https://github.com/Sashwath-s/ttihp-pinwheel) | Barrel core plus lanes with a phase template per bit |
| [as5161/tt-polyglot](https://github.com/as5161/tt-polyglot) | 4 cores, line coding unit, 100 programs, Hardcaml equivalence |
| [Nukebyt/sangam](https://github.com/Nukebyt/sangam) | Sampled lanes, SPI target lanes clocked by the pin, small LUT fabric |
| [samueleR546/ttihp-morphfabric](https://github.com/samueleR546/ttihp-morphfabric) | Embedded FPGA |
| [josusanmartin/wirelingo](https://github.com/josusanmartin/wirelingo), [LURAYD/camaleon](https://github.com/LURAYD/camaleon) | Learning an unknown protocol or line code; Lean theorems in wirelingo |
| [lblommesteyn/relwire](https://github.com/lblommesteyn/relwire), [Srujan0006/spex](https://github.com/Srujan0006/spex), [dwan-ith/wirespec](https://github.com/dwan-ith/wirespec) | One program for every role; timed automaton specifications; record and replay |
| [jlsviper/fipe](https://github.com/jlsviper/fipe), [kfilipekk/Spacewire_chip](https://github.com/kfilipekk/Spacewire_chip), [tavelarocque/protocol-emulator](https://github.com/tavelarocque/protocol-emulator) | Fault injection; time to digital converter; 68 of 68 catalogue protocols |
| [matthiasgoergens/protocol-emulator-notes](https://github.com/matthiasgoergens/protocol-emulator-notes) | Public design notes, including a popcount matcher for a sync word |

**Conclusion.** Barrel threads, deadlines, timed queues, CRC units, line code tables, long program lists and held-out protocol rounds are taken. Almost every receiver I read about still works on edges or single samples. I did not find a chip whose receiver compares whole loadable waveforms and whose clock recovery comes from that comparison. That is the gap I aim at.

## 2. The architecture

**The paragraph to remember.** Every wire protocol is a small alphabet of waveforms with a spelling rule on top. Letterpress stores the alphabet, not the protocol. A *letter* is a drawing of two wires over up to 16 ticks, loaded after fabrication. The chip can *say* a letter, and it can *hear* one: on every tick it compares the last 16 ticks of both wires with all eight letters at once and reports the nearest letter and how many ticks were wrong. That one comparison replaces the UART sampler, the Manchester decoder, the USB DPLL and the I2C bit engine. Clock recovery is the same comparison made one tick early and one tick late, so it works for any alphabet, including ones nobody has drawn yet. The number of wrong ticks, the *wear*, is one unit of margin that appears in the design tool, in the proof, in the simulation and in a register on the real chip.

**Blocks**
```
host SPI -> loader -> program SRAM 512x16 -> 4 thread barrel core (each thread: 1 instruction per 4 clocks)
                      data SRAM 1024x16  <->   |  say / spell / read / hunt commands, 32 bit words
                                               v
            voice 0..3, one per thread:  command queue -> speller -> player -> 2 output pins
                                         result buffer <- speller <- matcher <- 2 input pins
                                         NCO or pin edge tick, CRC32, break detector
```
- **Player.** Plays letters with no gap. Each wire in each tick is: low, high, x (release the wire, do not compare) or w (release, and stop time until the wire reads high). The w code is I2C clock stretching, written inside the letter. Each wire can be open drain.
- **Matcher.** 32 XOR gates and one popcount per letter, 8 letters, one result per clock, then a tournament for the minimum (lowest index wins a tie). A mask excludes ticks or letters.
- **Tracking.** When a letter is due, the matcher compares the best distance at ticks t-1, t and t+1 and moves the phase by one tick if a neighbour is better. No part of this logic knows the line code.
- **Speller.** A 16 state table. Sending: state and bit give letter and next state. Hearing: state and letter give the bit by searching the same entry. NRZI and bit stuffing are only table contents. A letter that the state does not allow stops the read with a "misspelt" flag: SE0, start of idle, code violation and stuff error are the same event. (linecraft has this kind of table. I claim only the combination with waveform letters.)
- **Exchange.** Any said letter can be heard back. ACK bits, read data, arbitration and loopback tests are one mechanism.
- **Break detector.** Aborts the voice within a few clocks on a chosen edge: CS_n rise for SPI, SDA edge while SCL is high for I2C START and STOP.
- **Core.** 4 registers of 16 bits per thread, 60 MHz, 15 million instructions per second per thread. It handles order and bytes. It never makes an edge that needs exact timing.

**Memories.** Two IHP macros: 512x16 for programs, 1024x16 for data. Four alphabets take 236 data words; a full 1518 byte Ethernet frame takes 759; both fit together (995 of 1024). Alphabets live in latches (64 bytes of letters and 32 of table per voice), because the matcher needs every bit on every clock.

**Pins.** ui[0..2] host SPI clock, data in, select. uo[0] host data out, uo[1] interrupt. uio[0..7] = P0 to P7, bidirectional. uo[2..7] = P8 to P13, outputs. ui[3..7] = P8 to P12, inputs. Any voice wire can go to any pin. Inputs pass a 2 flop synchroniser. 10BASE-T needs an external line driver, receiver and magnetics; USB needs two pins, series resistors and the 1.5 k pull-up.

**Host interface** (designed, **not yet written or simulated**). SPI mode 0, at most 10 MHz, sampled by the 60 MHz clock. A 16 bit header, then words with auto-increment: [15:14] space (0 program, 1 data, 2 mailbox, 3 control), [13] read, [11:0] address. Reads return one dummy word first. Control holds run bits, start addresses, status and wear per voice. The host uses the fetch slot of a stopped thread, so one thread can be reloaded while three keep running. A full load of both memories is 1536 words, about 2.5 ms at 10 MHz.

## 3. Instruction set and configuration format

All instructions are 16 bits. rd = [11:10], rs = [9:8] unless noted. This is what the prototype assembler emits.

| Op [15:12] | Name | Fields |
|---|---|---|
| 0 | SAY a b c | [11:10] count-1, [9] x exchange, [8:6] [5:3] [2:0] letters in time order |
| 1 | SPELL n | [11:7] n-1 bits, [6] x exchange, [5] update CRC, [4] send the CRC register instead of data |
| 2 | READ n | [11:7] n-1 bits, [6] raw letters, [5] update CRC. SYNC p,q: [6]=1, [4]=1, [11:9]=p, [2:0]=q, reads until p then q are heard |
| 3 | HUNT m,d | [11:4] letter mask, [3:0] largest distance. Locks the phase on the first good letter |
| 4 | BR cond | [11:8] cond, [7:0] signed offset from this instruction |
| 5 | BL / BNL k | [10:8] letter, [11] invert, [7:0] offset. Tests the last letter of the popped result |
| 6 | LDI | [9:8]: 0 load low byte, clear high; 1 load high byte; 2 add signed byte. [7:0] value |
| 7 | ALU | [7:4]: mov add sub and or xor shl shr addi cmp swap not (0 to 11). Shift and addi use [3:0] |
| 8, 9 | LD, ST | address rs + [5:0], [7] post-increment |
| A | MOVE | [9:6]: 0 getl, 1 geth (wait for a result, [5] pops it), 2 putl, 3 puth, 4 in, 5 out (host mailbox), 6 stat, 7 pins, 8 time, 9 wear, 10 crc low, 11 crc high |
| B | WAIT | [11:10]: 0 pin ([3:0] pin, [8] value, [9] with timeout), 1 timer, 2 flag [1:0], 3 voice idle, or break if [8] |
| C | DBNZ rd | [7:0] offset |
| D | CFG | voice word [9:4] = rd, or index from rs if [3] |
| E | FLOW | [11:10]: 0 jmp, 1 call, 2 ret with [9:0] address; 3 timer = now + r[1:0], or timer += r[1:0] if [9]; unit 16 clocks |
| F | CTL | [11:8]: 0 halt, 1 CRC start ([4:0] width-1), 2 speller state [3:0], 3 abort, 4 signal flag, 5 pin ([3:0] pin, [4] value, [5] drive) |

Conditions: 0 always, 1 zero, 2 not zero, 3 bad, 4 good, 5 CRC right, 6 CRC wrong, 7 host word ready, 8 host free, 9 negative, 10 break, 11 busy, 12 to 15 flags. Voice commands wait in a one deep queue and the last result waits in a buffer, so software may be late by almost a full word without a gap on the wire.

**Voice configuration, 59 words, loaded from data SRAM in 944 clocks (15.7 us) [M]**
- 0 to 31: eight letters of 4 words, wire A then wire B, 2 bits per tick, last tick at bit 0: 00 low, 01 high, 10 x, 11 w.
- 32 to 47: speller, one word per state: [2:0] letter for 0, [6:3] next for 0, [9:7] letter for 1, [13:10] next for 1, [14] take. take = 0 marks a stuffed letter that uses no data bit.
- 48: tick rate, ticks per clock in 1/65536, 0 = every clock. 49: [3:0] letter length-1, [7:4] largest distance, [8] track, [10:9] open drain, [12:11] tick source (NCO, rise, fall, both), [13] MSB first, [14] invert CRC on sending. 50: pins, 4 bits each: say A, say B, hear A, hear B (15 = none).
- 51, 52 CRC polynomial; 54, 55 CRC residue; 53: [3:0] tick pin, [7:4] hear delay, [13:10] break pin, [14] break on, [15] break mode; 56, 57 tick mask per wire; 58 letters that may be heard.

## 4. Programs

Two copies of the RTL talked to each other in simulation with separate clocks, four programs running at once on each chip: a 10BASE-T frame, a USB IN transaction, UART at 115200 and an I2C read with stretching. **30 of 30 runs passed with random data and random clock offsets from -12938 to +14496 ppm, and fixed offsets of 0 and ±15000 ppm passed too [M]**. Those runs keep the alphabets in flops; the latch version that went through layout passed 6 of 6 further runs [M]. Frames were compared with zlib and USB data with a separate CRC16 routine. The pins were also checked by a small independent script. Limits: zero-delay logic, 5 ns wires, no metastability model, and both ends are my own design. Sizes include a 7 word alphabet loader that one shared copy would replace. The eight programs use 145 words on one chip and 150 on the other.

**10BASE-T. Fits, both directions [M].** Letter length 6 ticks, one tick per clock, so one bit is 100 ns and each half is 50 ns.
Letters (wire A / wire B): 0 = `111000/000111`, 1 = `000111/111000`, 2 idle = `111111/000000`, 3 = release.
```
tx1: ld r0 r1 +      ; 8180  clock 0      transmit 35 words, receive 32 words
     putl r0         ; a080  clock 4      loop 6 instructions = 24 clocks
     ld r0 r1 +      ; 8180  clock 8      the wire needs 192 clocks for the same 32 bits
     puth r0         ; a0c0  clock 12     so the thread waits 87% of the time in SPELL
     spell 32 crc    ; 1fa0  clock 16     waits here until the queue is free
     dbnz r2 tx1     ; c8fb  clock 20
     spell 32 sendcrc                     ; FCS from the CRC register
     say 2 2 2                            ; 300 ns high, start of idle
rx:  hunt 3 2        ; lock on letter 0 or 1 with at most 2 wrong ticks
     sync 1 1        ; two ones in a row = end of the start delimiter
     read 32 crc     ; one read is always queued ahead
rx1: read 32 crc / getl r0 / br bad end / st / geth r0 pop / st / jmp rx1    ; 7 instructions = 28 of 192 clocks
```
Measured on the pins: 7 preamble bytes, correct delimiter and FCS, every edge spacing exactly 50 or 100 ns. One direction link test, 125 words, offsets 0, ±100, ±1000 and ±15000 ppm, with and without 6 ns random edge jitter: 13 of 14 runs have 0 errors. **The run at +15000 ppm with jitter fails**: it locks badly at the start and every word is wrong. Ethernet allows 100 ppm [?], where the worst wear is 3. One voice works in one direction at a time, so full duplex takes two. Link pulses and collision handling: paper only.

**USB low speed. Fits, host 56 words, device 51 words [M].** Letter length 10, one tick every 4 clocks: 40 clocks = 666.7 ns = 1.5 Mbit/s exactly. Letters (D+, D-): 0 = K (1,0), 1 = J (0,1), 2 = SE0 (0,0), 3 = release. (Low speed J is D- high.)
The speller does NRZI and stuffing: state = 8 x level + count of ones. `bit 1` keeps the level and adds 1. `bit 0` toggles the level and clears the count. At count 6 the entry has take = 0 and toggles.
```
     state 1 / hunt 1 2 / sync 0 0    ; J before, then KK ends the sync field
     read 8 / read 16 crc / read 16 crc ...  ; SE0 is misspelt, so the read stops = end of packet
     br crcok good                    ; residue 800D
     say 3 3 3                        ; turnaround, silent
     say 0 1 0 / say 1 0 1 / say 0 0 / state 1 / spell 8 / spell 16 crc ... / spell 16 sendcrc
     say 2 2 1 / say 3                ; SE0 for 2 bits, J, release
```
Each 16 bit step has 640 clocks or more and needs at most 20 for the program. The device starts its reply 2.7 to 2.9 bit times after the SE0 to J edge [M]; the limits are 2 and 6.5 [?]. Link test at up to 20000 ppm with up to 16 ns jitter: 0 errors in 10 runs. It fails at 30000 ppm. Not simulated: bus reset, keep-alive, enumeration.

**UART. Fits, transmit 16 words, receive 19 [M at 115200].** Letter length 8, letters 0 = low, 1 = high, tick rate = 8 x baud.
```
tx:  in r0 / putl r0 / say 0 / spell 8 / say 1 / jmp tx       ; 6 instructions = 24 clocks per byte
rx:  hunt 1 1 / read 8 / read 1 raw / geth r0 pop / geth r1 pop / bnl 1 rx / shr r0 8 / out r0 / jmp rx
```
`hunt 1 1` finds a start bit that matches in at least 7 of 8 ticks, so a glitch shorter than most of a bit cannot start a byte. A break or a missing stop bit fails `bnl`. Rates above 1 Mbaud should work but are not tested.

**I2C, 400 kHz class. Fits, controller 38 words, target 48 [M].** Controller letters, 8 ticks of 312.5 ns, SCL / SDA:
0 = `0000w110/00000000`, 1 = `0000w110/11111111`, START = `11111110/11110000`, STOP = `0000w111/00000011`.
```
     say 2 / puth addr / spell 8 / say 1 x / getl r0 pop / bnl 0 nack       ; say 1 x = release SDA and hear the ACK
     puth ffff / spell 8 x / say 0 / getl r0 pop ... say 1 / say 3          ; read a byte, ACK, last byte NACK, STOP
tgt: waitbrk / pins r0 ...  ; break = SDA edge with SCL high: START if SDA is low, STOP if high
     puth ffff / spell 8 x  ; letters are 2 ticks long and the ticks are the SCL edges
     pin SCL 0 oe / say 0 / (work) / pin SCL 0                              ; stretch, ACK, think, release
```
Measured: 390 kHz, SCL low 1567 ns, high 994 ns, setup 1250 ns, one START, one STOP, and an 18 us stretch obeyed. The target changes SDA only 57 to 67 ns after SCL falls. The rule is 0 ns at the pin, but 300 ns is the safe value [?], so the target needs a delay letter. The tick rate for 100 kHz is one constant. Arbitration loss works in principle (the exchange is heard wrong) but is not simulated.

**SPI controller and target, all four modes. Fits, with a speed limit [M].** Controller: letter length 8, SCK letter `00011110` (mode 0), `11110000` (1), `11100001` (2), `00001111` (3), with MOSI on wire B; `spell 24 x` sends and hears at once. Target: letters of 2 ticks, ticks from SCK edges, break on CS_n rise.

| Highest passing rate, 700 ppm offset | Modes 0, 2 | Modes 1, 3 |
|---|---|---|
| Target reply already queued | 7.5 MHz (highest tried) | 1.88 MHz |
| Target chooses the reply after the command byte | 1.88 MHz | 0.94 MHz |

The target samples SCK with the system clock, so real pads lower this. I would promise 5 MHz, not 7.5. A flash emulator at 20 MHz does **not** fit.

**What does not fit at all:** 100BASE-TX, full speed USB receive (5 clocks per bit; not tried), more than 2 wires per voice (parallel buses use pin instructions, or voices started by flags), and line codes with more than 8 letters, such as 8b/10b. CAN, SWD, JTAG, PS/2, 1-Wire and WS2812 have letters on paper and no simulation yet.

## 5. Area and clock

The 8x4 die is 1724.16 x 710.64 um = 1,225,257 um2. One of the 32 tiles is therefore 38,289 um2 on average.

| Block | Cells | um2 | Tiles | Source |
|---|---|---|---|---|
| 4 matchers | 7,892 | 95,804 | 2.5 | [M] Yosys, before layout |
| 4 voices without matchers | 16,568 | 342,036 | 8.9 | [M] same |
| Core, registers, pin routing | 5,860 | 82,806 | 2.2 | [M] same |
| Wrapper | 31 | 1,475 | 0.1 | [M] same |
| Logic above, summed | 30,351 | 522,121 | 13.6 | [M] |
| **Logic above, placed and routed, with buffers and clock tree** | 48,701 | 753,230 | 19.7 | [M] LibreLane, run 2 |
| Two SRAM macros (45,309 + 79,674) | | 124,983 | 3.3 | macro size from the kit |
| Host SPI port and loader | 1,500 | 20,000 | 0.5 | [E] |
| **Total** | | **about 898,000** | **23.5** | **73% of the die** [E, sum of the rows] |

Both layout runs used a 1540 x 710 um die (the 8x4 die minus the macro area) with the SRAMs replaced by ports with assumed delays. Both finished with 0 routing errors, 0 antenna violations and 0 LVS errors, so this logic does route at 73% of the core area (run 2) without macros in the way. Counted the same way, against core area and not die area, the full chip would be near 77% [E], denser than the 65 to 67% others report. That is the main argument for the cuts in section 8. KLayout and Magic DRC were switched off, and there was no Tiny Tapeout wrapper, precheck or macro placement.

**Clock target 60 MHz (16.67 ns).** After routing, with extracted wires [M]:

| Worst setup slack | Slow, 1.08 V 125 C | Typical | Fast | Failing endpoints | Cell area |
|---|---|---|---|---|---|
| Run 1, flow optimises the typical corner | **-3.28 ns** | +1.25 ns | +3.64 ns | 978, slow only | 707,093 um2 |
| Run 2, same RTL, flow optimises the slow corner | **-0.39 ns** | +2.80 ns | +4.59 ns | 17, slow only | 753,230 um2 |

Hold passes at all corners in both runs (at least +0.07 ns). Run 2 still has 55 slew and 2 load violations to repair. So **60 MHz closes at typical and fast, and misses the slow corner by 0.39 ns (about 58.6 MHz)**. All 17 failing paths are one path type: letter latch, wait-for-high test, tick, next bit, speller, CRC register. It needs one pipeline register, which I have not yet written. Program SRAM access is about 7.2 ns at the slow corner and goes straight into the instruction register, so it is not critical.

## 6. Verification plan

**One statement for every alphabet, not one test per protocol.** Most entries prove things about the machine or about each code. Here the main theorem is about alphabets that do not exist yet:
1. *Hearing.* For every alphabet, mask and window: if every other audible letter differs from letter k in at least 2e+1 compared ticks, and at most e ticks are wrong, the matcher returns k with distance at most e. **Proved on the real matcher for 2 letters of 4, 8 and 16 ticks and for 8 letters of 4 ticks [M]. 8 letters of 8 and 16 ticks did not finish in 10 minutes each [M]**. The plan is to split it: one lemma per letter, then the tournament alone.
2. *Spelling.* For any table that can be read back in the states it visits, any bit string of any length returns unchanged. **Proved by induction on the extracted table logic [M]; when I remove the readability assumption the proof fails, as it should [M].** It still has to be bound to the full voice.
3. *To prove next:* the player has no gap between queued letters; an output pin of one voice never depends on another voice; tracking moves at most one tick per letter; break releases the pins within a fixed number of clocks; no instruction can lock up a thread other than its own.

**The same number from desk to silicon.** The alphabet tool will print the guaranteed margin e and refuse an alphabet with e below the request (today this is a separate calculation). Values now: 10BASE-T data letters differ in 12 ticks, data against idle in 6 (e = 2); USB J against K in 20, against SE0 in 10 (e = 4); UART in 8 (e = 3). I2C hearing differs in 2, so e = 0, which is honest: it samples like any other I2C. Simulation records wear, and the chip reports wear per voice. A judge can ask "how close was this link to failing?" and read the answer.

**The rest of the plan**
- Golden model in Python written from section 3 only, not from the RTL. Lockstep compare of pins, registers and results every clock.
- Random programs, random alphabets and random tables, weighted toward short letters, ties, tick stalls, breaks and full queues. Coverage on (command, queue state, tracking move, break).
- Independent checkers: sigrok decoders, zlib, a cocotb USB host and an Ethernet model that I do not write. My own two ended tests can hide a shared misunderstanding; this is the largest hole today.
- Channel model: jitter, duty distortion, offset, glitches, missing edges, random resolution of the synchroniser. Publish error rate against wear.
- Mutation tests on the RTL, with a published kill rate and each survivor explained. Every proof ships with a broken variant that must fail.
- Gate-level simulation of every protocol program at reset, load and run, with delays from the final layout at all three corners.
- Held-out set: ten protocols chosen and sealed by hash before the RTL freeze, opened after it, with the failures published too. (Others do this; it is needed, not new.)
- Bugs the prototype already found, for the write-up: a release letter that was always "heard" (distance 0), a phase reload off by one, a loose hunt that locked at the wrong phase. The margin check in the tool would catch the first.

## 7. The automated keep-or-discard loop

**Change allowed:** RTL inside voice, matcher, core and host port, plus flow settings. **Fixed, read-only and hashed:** section 3, golden model, properties and their assumptions, test benches, checkers, the sealed set, the clock constraint, pin list, macro list.

**Gates, cheap first; any failure discards the change**
1. Lint, no inferred latches except the named configuration array, no new waivers (seconds).
2. Directed programs and 2,000 random lockstep programs with a fresh seed (minutes).
3. All proofs pass and all broken variants fail; covers stay reachable, so a proof cannot pass because nothing happens.
4. Four protocol link test at 5 offsets: worst wear may not rise and data must be equal.
5. Synthesis with slow corner timing. The best of each batch goes through full layout, precheck and gate-level tests.

**Metric.** Phase A, until slow corner slack after routing is at least +0.5 ns at 60 MHz (today -0.39 ns): maximise slack, with area at most 760,000 um2 of routed logic. Phase B: minimise routed logic area while slack stays at +0.5 ns. Keep a change only if it wins by more than the noise measured from three placement seeds (I expect about 1% area and 0.2 ns [E]). Program size and highest SPI target rate are reported, never traded. Humans spend the saved area, the loop never adds features.
**Safety.** One commit per kept change with its numbers; every 20 kept changes rerun everything from a clean checkout with new seeds; at any failure return to the last clean point. The loop user has no write access to the fixed files.

## 8. Risks, cuts and schedule

| Risk | What I do |
|---|---|
| Slow corner timing at 60 MHz | One register in the path from the letter latch to the CRC, then more layout effort. 10BASE-T needs a clock that is a multiple of 20 MHz; the rest works at any clock by changing the tick rate |
| Utilisation near 73% with two macros | Place macros on day 3, before features. Fallback below |
| Latch configuration array in gate-level simulation | Tested in layout from day 3. Flops cost about 15,000 um2 more per voice before layout, so 4 voices would not be comfortable |
| Both ends of the link tests are mine | Independent checkers from day 5 |
| HUNT has no timeout in the prototype (the thread can abort, but must not wait on it) | Add a timer stop, small |
| Novelty: someone may have matched waveforms in code I did not read | Search again before the write-up and cite |

**Cut order:** (1) data SRAM 1024 to 512 words, frames then stream through the mailbox, saves about 35,000 um2; (2) 4 voices to 3, saves about 158,000 um2 routed [E]; (3) letters from 8 to 6; (4) live wear registers. Never cut: matcher, tracking, proofs, independent checkers.

| Days | Dates | Work and exit test |
|---|---|---|
| 1 to 3 | Dec 16 to 18 | Repository from the template, prototype RTL cleaned, two macros placed, first layout of any quality, specification of section 3 frozen as draft |
| 4 to 7 | Dec 19 to 22 | Host port, golden model, lockstep, CI. Exit: UART and SPI loaded through the host port and passing |
| 8 to 11 | Dec 23 to 26 | Timing fix, proofs 1 and 2 on the full voice, independent USB, I2C and Ethernet checkers |
| 12 to 14 | Dec 27 to 29 | **Submittable: passing layout and precheck, gate-level UART, SPI, I2C, assembler, basic documents.** If the full chip does not route here, submit 3 voices; if only the slow corner fails, submit and state the slow corner limit |
| 15 to 21 | Dec 30 to Jan 5 | Loop runs. CAN, SWD, JTAG, PS/2, 1-Wire programs. USB enumeration and Ethernet link pulses. Channel model. **Instruction set frozen on day 18** |
| 22 to 25 | Jan 6 to 9 | Proof 3 list, mutation round, FPGA run if a board is at hand. **RTL frozen on day 25** |
| 26 to 29 | Jan 10 to 13 | Sealed protocols opened, results published. Final layout, gate-level tests at all corners |
| 30 to 33 | Jan 14 to 17 | Write-up, AI use statement, interactive alphabet drawing page, clean clone test. Submit on day 33, one day before the deadline |

**What I am least sure of:** that the whole chip, with two SRAM macros, the host port and about 73% utilisation, routes and closes 60 MHz at the slow corner. The logic alone misses by 0.39 ns today, macros block wires, and the host port is not written. If it fails, 3 voices remain: about 60% of the die, and still 10BASE-T in one direction, USB and one more protocol at once.
