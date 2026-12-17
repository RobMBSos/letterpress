# Twintrace | A protocol emulator with a controlled experiment on every wire

## 1. The field

I checked these public descriptions on 15 December 2026. Competitor results are author claims. I did not reproduce their runs.

* [RP2040](https://github.com/raspberrypi/pico-sdk/blob/master/src/rp2040/hardware_regs/include/hardware/platform_defs.h) has two PIO blocks. [RP2350](https://github.com/raspberrypi/pico-sdk/blob/master/src/rp2350/hardware_regs/include/hardware/platform_defs.h) has three. Each has four machines and 32 shared instruction slots. [Pico examples](https://github.com/raspberrypi/pico-examples#pio) already cover serial protocols and Manchester TX/RX. A small pin ISA alone is familiar.
* [TI PRU-ICSS](https://www.ti.com/tool/PRU-ICSS-INDUSTRIAL-SW) runs time-critical industrial link firmware, including EtherCAT and PROFINET, beside a host stack. Offloading deterministic work is established.
* Ken Pettit's [PRISM](https://kdp1965.github.io/ihp-um-janestreet-prism/) puts two programmable 16-state machines beside TinyQV, with SRAM FIFOs and PSRAM DMA. It lists USB, Ethernet and SpaceWire. Its [CMOS5L port](https://github.com/kdp1965/ihp-um-janestreet-prism) uses latch configuration arrays.
* [Wirelingo](https://github.com/josusanmartin/wirelingo) reports three private SRAM cores, live replacement, 96 programs and learning a responder from traces.
* [Nuntius](https://github.com/AKLN0401/Nuntius) reports two engines, 50 protocol families, post-freeze random challenges, Linux USB simulation, OpenOCD and encoding proofs.
* [PivotVLSI](https://github.com/pivotvlsi/jane_street_asic_protocol_emulator) targets ten pipelined accumulator cores with ten SRAMs and two pin groups. These are all Tiny Tapeout competition projects.
* [Public search](https://github.com/search?q=%22Jane+Street%22+%22protocol+emulator%22&type=repositories) is much larger than this sample. I cannot establish priority or independently confirm any competitor's silicon, GDS or compliance.

## 2. One architecture

Give a judge a frame and a bit number. Run it three times. First send the original. Then flip that payload bit and regenerate the checksum. Finally send the same changed payload with the original checksum. The other lane reports exactly which frames it accepted. Even if stuffing moves every later edge, the experiment still hits the requested bit. Supply a machine-checkable proof of the difference between runs. Repeat on a made-up format after freezing the RTL. This is the feature I would build the entry around.

Two identical autonomous lanes at 60 MHz. Each owns four adjacent UIO pins A,B,C,D in ascending order, a two-flop sampler plus history per pin, registered data and enables, an 8-bit shift register X, a 7-bit PC, a delay counter and a stream unit. No shared fetch or pin arbiter.
Each lane has one synchronous 512x32 single-port SRAM. Words 0..127 hold code. Words 128..511 hold 1,536 bytes, little endian. During a stream the sequencer parks. The stream unit owns the port, with a current word and a spare word. Even at six clocks per bit it has 192 clocks per word. Prefetch before launch or while armed. Flush partial RX words with zero padding.
The stream unit combines a phase counter, edge detector, two half-symbol selectors, differential state, run counter, reflected feedback register and a one-shot bit comparator. Record the first error, logical bit count, physical slot count and hit flag. No protocol number enters the RTL.
Use a board jumper between lanes for end-to-end trials. They can also run unrelated programs, such as a UART receiver and an I2C controller. Four pins per lane limits simultaneous buses.
Pin inputs are synchronized continuously, including while driven.
Host uses ui[7:0] and uo[7:0] as separate byte buses. RP2350 PIO supplies the common clock or follows the board clock with verified setup/hold. Idle input 00. Send A5, op, lane, address low, address high, then four little-endian bytes for writes, one byte per rising edge. Only idle recognizes A5.
Ops 1 write, 2 read, 3 run at low 7 address bits, 4 stop. Read response starts four edges after address high, four bytes then status. Other ops return status at that same offset after last request byte. Leave bus idle through response. Status bits 0..2 are busy, error, rejected. Upper bits zero.
Addresses 0..511 SRAM, 512..527 config, 528 X, 529 PC, 530 logical count, 531 physical count, 532 flags (hit, CRC bad, coding error, overflow, timeout from LSB). Reject busy writes, SRAM reads and restart. Snapshot live status reads. END clears busy. A run starts with pins released. Stop releases pins and invalidates partial RX. Reset or deselection clears run and enables. Reload before use. Host optional after launch.

## 3. Binary contract

All fields unsigned. Unused bits zero. Hex constants use 0x. Instructions occupy one word. Opcode [31:28]. A normal instruction fetches on one edge and commits on the next. Consecutive commits are two clocks apart. Wait holds the fetched word and tests every clock. Branches cost the same. PC wraps modulo 128. No delay slot.

* 0 END freezes X and flags, leaves final pins stable until stop or run. 1 LDI loads X from [7:0].
* 2 IO and 3 WAIT share [27:24] condition, [23:20] mask, [19:16] enables, [15:12] values, [11:9] source, [8:6] shift, [5:4] sample pin. Pin mask bit 0 is A. Only masked pins change. IO requires condition 0.
* Conditions 0 always, 1..4 A..D high, 5..8 A..D low, 9 X equals compare byte, 10 X differs, 11 error, 12 hit, 13..15 reserved. WAIT commits actions only when true. Wait timeout in clocks from config 0 [31:0], zero infinite. Timeout stops and releases.
* Source 0 literals. 1 or 2 replaces B value with old X bit 0 or 7. 3 replaces B enable with inverse X[7] and forces its value low. 4 replaces D value with X[7]. Shift 0 none, 1 right inserting sample at bit 7, 2 left inserting sample at bit 0, 3 right or 4 left with zero fill. All read old state.
* 4 GAP [15:0] adds that many clocks after its own commit. Thus action, GAP(n-4), action gives n clocks for n >= 4. 5 Jcc [27:24] condition, [15:8] compare byte, [6:0] absolute target. WAIT comparison uses config 1 [7:0].
* 6 STREAM runs descriptor below, then resumes at PC+1 after drain. 7 ERROR sets sticky coding error. Unassigned opcodes and invalid encodings trap and release. Run clears flags, X, counters and pin enables.
* Opcode 8 NEXT [6:0] target increments a three-bit counter, jumping on non-wrap. Starts zero at run, returns to zero after eight passes. No nesting.
* Config 2 bits [7:0] period P (6..255), [9:8] first selector, [11:10] second selector, [12] initial level, [13] paired output, [14] receive, [15] edge tracking, [19:16] stuff threshold S, [21:20] termination, [22] append/check CRC, [23] acquire from first transition, [24] end on carrier loss.
* Selectors 0 data, 1 inverse data, 2 previous level XOR inverse data, 3 previous level XOR data. Both use the preceding slot's final level. Split at floor(P/2). TX uses A and optionally B=inverse A. RX inverts the first selector, checks the second, checks complementary inputs when paired. No shift on stuffed slots.
* Config 3 [13:0] total source bits N, [27:14] skip H before CRC and injection. Config 4 polynomial, 5 initial state, 6 final XOR, 7 expected raw RX residue, 8 [5:0] width W=1..32. Mask to W bits. Update r=(r>>1) XOR (poly if r[0] XOR bit else 0).
* Config 9 [13:0] zero-based index relative to H, [14] armed, [15] preserve original CRC. Clear hit at stream start. Flip once on TX, before stuffing. Feed changed bit to CRC unless preserve is set. S counts transmitted logical ones from slot zero. Insert a zero after S ones even at end. RX requires and removes it. S=0 disables.
* TX takes N bits LSB first from data RAM and optionally sends W bits of r XOR final, low first, without further feedback. RX stores up to N bits including any trailer, feeds all after H, compares residue at end. Fixed length ends after N plus any pending stuff. Variable length uses N as a cap, flags excess. N <= 12288. Reject short CRC fields.
* Termination 0 releases immediately, 1 sends paired 00 for 2P then idle initial pair for P and releases, 2 holds A high for P then releases. RX mode 1 detects 00 before decoding a slot and checks the end sequence. Mode 2 with carrier uses C high for valid symbols. Config 10 [31:0] absolute active stream watchdog, zero disables. Config 11..15 reserved. Clear unspecified fields. Use W=32 when CRC is disabled. Stream drives only A and its optional partner. RX releases all pins.
* Count physical slots before termination including stuffing. Count logical RX/TX bits before termination including headers and CRC. Config 9 indexes only source bits after H. Clamp counters on overflow and release with error.
* RX first-transition acquisition defines tick 0 on synchronized A leaving initial level. Otherwise start at C rise when carrier enabled, else on launch. For equal selectors sample at floor(P/2). Track a boundary transition within ±floor(P/4) of prediction by setting that boundary to the observed edge. For opposite data selectors use the midpoint algorithm below. Count only complete symbols.

## 4. Programs and timing

Executable notation for the proposed assembler. Brackets repeat at assembly time. Lists expand in order. These are hand-scheduled programs. Only the CRC/injection slice has run.
`out` means IO, `wait predicate` means WAIT. Arguments on the same instruction act together. Omitted pins hold. 0/1 drive, z releases, x0/x7 select old X, od selects source 3. R(p), L(p) shift right/left sampling p. >> and << zero-fill. Branch labels cost nothing.
`at n` between actions inserts GAP(n-4). `hold n` after an action is the same gap before the next instruction. All times are 60 MHz clocks.

### UART, 8N1 at 115200

    TX: LDI 0x53
        out B=1
        at 521
        out B=0
        [at 521, out B=x0 >>] x8
        at 521
        out B=1
        hold 521
        END
    RX: wait B=1
        wait B=0
        at 260
        J(B high,RX)
        [at 521, out R(B)] x8
        at 521
        J(B low,bad)
        END
    bad: ERROR
         END

First data sample at 781, last at 4428, stop at 4949 from observed start. Actual baud 115163.1. Each image below 26 words. Read X after RX. Separate lanes give full duplex.

### SPI, all four modes, one full-duplex byte

A=SCK, B=MOSI, C=CS active low, D=MISO. Substitute i=CPOL, j=1-i. Each row inside a repeat is a single action unless it contains a gap. Controller half-period 12 clocks, 2.5 MHz. Slave test limit 1 MHz with CS setup and hold >=12 clocks.

    master: LDI 0xa6
            out A=i B=x7 C=1 D=z
            at 12
            out C=0
    phase0: [at 12, out A=j L(D), at 12, out A=i B=x7] x8
    phase1: [at 12, out A=j B=x7, at 12, out A=i L(D)] x8
            at 12
            out C=1
            END
    slave:  LDI 0x39
            wait C=1
            wait C=0 D=x7
    phase0: [wait A=j L(B), wait A=i D=x7] x8
    phase1: [wait A=j D=x7, wait A=i L(B)] x8
            wait C=1 D=z
            END

Include only the selected phase line. X becomes the received byte. In phase 0 the trailing update sees the already shifted X. In phase 1 preload is harmless. Master 39 words, slave 21. Assumes complete frames and no second target driving D within four clocks of deselect. Early CS abort needs a guard before multi-target use.

### I2C, one-byte write to 7-bit address 0x52

A=SCL, B=SDA. Use only 0 and z with external pull-ups. L,H = 84,66 for Fast or 312,288 for Standard. L starts at drive low. H starts at sampled high, so actual rates are slightly below 400/100 kHz and follow stretching. For this example allow rise and synchronizer delay before sampling. Enable a finite timeout.
`bitloop` is a label, not a repeat directive.

    controller: wait A=1
                wait B=1
                hold H
                out B=0
                at H
                out A=0
    send(v):    LDI v
    bitloop:    out B=od <<
                at L-4
                out A=z
                wait A=1
                at H
                out A=0
                NEXT bitloop
                out B=z
                at L-4
                out A=z
                wait A=1
                at 30
                J(B high,fail)
                at H-30
                out A=0
    stop:       at 6
                out B=0
                at L-6
                out A=z
                wait A=1
                at H
                out B=z
                END
    fail:       ERROR
                out A=0
                J(always,stop)

Expand send(0xa4), send(0x5a) in place with local labels. First bit setup at low+4, later at +4, giving L low clocks. ACK release at +4. Stop after second ACK or NACK. Under 60 words. Single controller, idle bus at entry.

    target: wait A=1
            wait B=1
            wait B=0
            J(A low,ignore)
            wait A=0
    addr:   wait A=1 L(B)
            wait A=0
            NEXT addr
            J(X!=0xa4,ignore)
    ack:    out A=0 B=0
            at 180
            out A=z
            wait A=1
            wait A=0
            at 4
            out B=z
    data:   wait A=1 L(B)
            wait A=0
            NEXT data
            <same ack body>
            wait A=1
            wait B=1
    ignore: END

Under 32 words. The eighth falling edge precedes the first stretch drive by six internal clocks plus sample latency. Use 600 instead of 180 to force stretching at 100 kHz. X holds 0x5a. Assumes a clean START, address write, one byte, STOP. Read direction, repeated START, glitch filter and arbitration remain extensions.

### Low-speed USB digital packet

Load config by field as above. Both images are STREAM, END. P=40, both selectors 2, initial A=1 (D-), B=D+, paired, S=6, termination 1. RAM bytes 0x80 0xc3 0xff 0x00 for SYNC, DATA0 and two payload bytes. TX N=32, H=16, CRC enabled, W=16, poly=0xa001, seed=final=0xffff.
Slots 0..7 are K J K J K J K K. Zero toggles at tick 0, one holds. The last SYNC one counts. After six ones schedule a toggling zero for 40 clocks and freeze logical index and CRC. Send complemented CRC low byte first, then SE0 for 80 clocks and J for 40. Index 0 changes the first payload bit. Preserve mode must produce a residue error.
RX sets receive, acquire and tracking, N=96 cap, residue 0xb001. Use observed J to K as origin. Sample tick 20, retime on each near-boundary transition. Seven slots at 1.5% relative error drift 4.2 clocks, within the ten-clock window before jitter. Check SYNC, PID complement and length in host. Corrupt stuff, SE1 or short SE0 sets coding error.
Token example uses 0x80 0xe1 then eleven zero address/endpoint bits, N=27, H=16, W=5, poly=0x14, seed=final=31, RX residue 0x06. ACK uses 0x80 0xd2, N=16, CRC off. Select expected receive format before arming. Fits packet experiments. No autonomous enumeration, turnaround guarantee or electrical USB claim. Use a suitable external line interface.

### 10BASE-T digital burst

STREAM, END. P=6, selectors 1 then 0, initial 0, unpaired, S=0, termination 2. A drives a differential line interface. Seven 0x55 then 0xd5, six 0xff, source 02:00:00:00:00:01, type 0x88b5 in network order and 46 zero bytes. N=544, H=64. CRC on, W=32, poly=0xedb88320, seed=final=0xffffffff. Send low FCS byte first.
For one, drive low on clocks 0,1,2 then high on 3,4,5. Zero reverses both. 576 bits take 3456 clocks. Keep at least 576 idle clocks before another burst. Max untagged frame with preamble and FCS uses 1526 bytes. No concurrent host service needed.
RX sets C carrier, end on loss, receive and tracking, N=12288 cap, residue 0xdebb20e3. Require C rise aligned to first half within one tick. Predict midpoint at +3. Accept exactly one A edge in predicted tick ±1. Rising means one. Check stored adjacent levels, ignore boundary edges three ticks away. Predict next center from accepted edge +6. Missing or extra center is an error. Commit final decoded bit before carrier fall. Check preamble and SFD in host.
I ran a Python edge model on 12,208 random bits (Random(42), getrandbits(1) per bit). Add alternating +J,-J to successive edges, scale nominal times by 1+ppm/1e6 before adding jitter, round arrivals up to ticks relative to sampled carrier. Sweep 16 initial phases k/16 and -200, 0, +200 ppm. Accept the first edge in each predicted window and compare every decoded bit and length. At J=0 and 0.25 clocks, 48/48 bursts passed each. At 0.5 only 16/48 passed. This measures the algorithm under one stress pattern, without metastability or analog effects.
Fits with a conditioned digital source and aligned carrier. Free-running acquisition from arbitrary cable activity, squelch, link pulses, collision handling and analog compliance are unproved or absent. Do not promise interoperability. Use external level conversion on all buses as needed for 1.2 V.

## 5. Physical budget

[Contest](https://blog.janestreet.com/protocol-emulator-asic-competition/) nominal 32 × 202 × 155 = 1,001,920 µm². Both lanes included below. Estimates except marked rows. Cell counts exclude hard macros.

| Block | cells | µm² |
|---|---:|---:|
| Two 512x32 1P macros, LEF measured | 0 | 159,440 |
| PC, decode, X, waits and loop | 2,600 | 46,000 |
| Config and host transport | 3,400 | 78,000 |
| Pin registers, CDC, enables | 950 | 19,000 |
| SRAM mux, packing and prefetch | 2,200 | 45,000 |
| Phase, tracking, selectors, stuffing | 3,100 | 55,000 |
| Two CRC and flip slices, mapped ×2 | 524 | 8,774 |
| Width, seed, residue, trailer and bypass | 1,450 | 24,000 |
| Watchdogs, counters, flags | 1,850 | 37,000 |
| Clock tree, buffering and repair reserve | 1,800 | 26,000 |
| **Total** | **17,874** | **498,214** |

About 40.2% standard-cell occupancy outside macros before halos. Place one macro at each end with pin access inward where orientation permits. Check real template dimensions, 15 µm halos, power access, ExtendPowerStripes, LVS and macro DRC against the [walkthrough](https://kdp1965.github.io/ihp-um-janestreet-prism/ihp_sram_macro.html). LEF RM_IHPSG13_1P_512x32_c2_bm_bist is 416.64 × 191.34 µm.
Measured a standalone 32-bit reflected variable-poly step with all-ones clear, 14-bit index/count, arm, preserve and sticky hit. Yosys 0.71 synth -noabc, dfflibmap, ABC, stat with sg13cmos5l_stdcell_typ_1p20V_25C in iic-osic-tools:2026.11 gave 262 cells, 4387.1814 µm² per lane. No placement. Full budgets are hypotheses.
Icarus sent ASCII 123456789 LSB first. Checked every emitted bit. Final complemented CRCs were 0xcbf43926 clean, 0x702c9b3e flipping index 3 with feedback, 0xcbf43926 flipping with preserve. Python zlib agreed on changed bytes 923456789. This tests neither complete lanes nor pads.
60 MHz requires 16.67 ns. Suspect SRAM Q to condition decode to PC and index equality through XOR to CRC fanout. Precompute next hit one tick early in stream slack if needed. Constrain synchronous host separately, synchronize external pins, time all corners including slow 1.08 V 125 C, inspect hold and pad paths. No full-chip frequency measured.

## 6. Verification that a judge can replay

* Build an independent Python edge calendar from transactions and polynomial long division. Separately model binary instructions cycle by cycle. Compare pad value, OE, host bytes, flags and RAM on every commit. Save seeds, binaries, VCD and a first-divergence report.
* Formal with SymbiYosys. Prove unique port owner, no writes into code while streaming, stable WAIT, bounded timeout, open-drain safety for constrained images, no counter step on stuff, and correct bit packing across word boundaries. Cover a hit at bits 31 and 32 and a stuffed final bit.
* Main exhibit is a three-copy relational proof. Align copies by accepted logical index with stalls, not wall time. Prove identical prefixes, exactly one changed payload bit in both variants, identical original and preserved feedback states, and recomputed feedback equal to a reference on modified data. Assume valid in-range index and completed frame. Prove progress separately under bounded waits. Publish bounds, assumptions and failing traces from deliberately broken variants.
* Generate legal random binaries plus trap cases, branch wraps, aborted loads, asynchronous phase offsets and concurrent hostile host traffic. Independent UART/SPI/I2C monitors check edge setup, stops, ACK and stretch. USB and Ethernet monitors decode independently, sweep ppm, jitter and malformed endings, and report acceptance boundaries.
* Run post-route netlist with macro models, reset/reload and two-lane loopback. Add min/max SDF where supported. Check X propagation and correlate with STA. Archive precheck, DRC, LVS and tool versions. Freeze silicon then publish a novel stuffed differential format and its three captures using only config changes.

## 7. Automated keep or discard

Freeze ISA, cycle traces, pin map, SRAMs, PDK, constraints, checker sources, formal assumptions, test seeds and benchmark images. Mutate one RTL or placement choice in scratch. Require sequential equivalence at visible boundaries, all proofs and tests, 60 MHz all-corner setup/hold, zero routing overflow and clean signoff under the same documented macro policy. No weakened exceptions.
Rank passing candidates by minimum setup slack across three fixed route seeds rounded down to 0.1 ns, then smaller median placed cell area, then lower switching on fixed traces. Stop rewarding slack above 2 ns. Use synthesis as a cheap filter. Promote only after full routes and hidden rotating regressions. Record rejected deltas and tool hashes. Until first clean baseline, track violations separately and never promote a failing run.

## 8. Risks and 33 days

Highest uncertainty is Manchester RX with real carrier skew and quantized edges. Cut cable RX first, retain TX and digital loopback. Next cut variable-length streaming and automatic trailer checking in favor of fixed test frames. Protect both lanes, the three-way experiment, basic buses and evidence. If area is tight shrink watchdogs before losing a lane.
* Days 1..3 lock template and pins, harden two empty macro wrappers, test host loading and create CI.
* Days 4..7 implement sequencer, assembler, reference model, all basic roles and dual-lane monitors. Route nightly.
* Days 8..10 add fixed-length raw stream and paired CRC experiment. Prove slice and port safety. Freeze fallback.
* Days 11..14 close timing and precheck, gate-simulate, finish ISA, examples, verification report, required tool-use disclosure and reproducible GDS. Keep this submittable baseline intact.
* Days 15..20 add stuffing, phase tracking and USB vectors. Days 21..25 add Manchester, carrier sweeps and FCS. Keep only passing extensions.
* Days 26..30 finish relational proofs, independent challenge, physical reruns and demo. Days 31..33 reproduce from clean checkout, review evidence, freeze release candidate and leave submission margin.
