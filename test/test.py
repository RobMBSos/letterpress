# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Tests of the whole chip through its pins only, so they also run on the gate netlist."""

import random
import re
import sys
import zlib
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.handle import Deposit
from cocotb.triggers import ClockCycles, FallingEdge, Timer

from chip import CLOCK_PS, CONTROL, DATA, GATES, MAILBOX, PROGRAM, Chip, rounds
import alphabet
import tape as keep
import programs as p
from asm import assemble


CLOCKS = []


STORAGE = []


def settle(dut):
    """Real storage wakes up as 0 or 1, never as the unknown of the simulator. On the gates every
    flip-flop and latch starts at a random value, so nothing may depend on how the chip wakes up.
    Both chips get their values at the first reset of the simulation, also the second chip that
    most tests leave alone. Only then does the reset clear every flip-flop as it does in the real
    chip: a value set on a flip-flop that was already reset stays on its output, through any later
    reset, until the cell stores a different value."""
    if not GATES:
        return
    if not STORAGE:
        text = (Path(__file__).parent / "gate_level_netlist.v").read_text()
        names = re.findall(r"^\s*sg13\w+_(?:s?df|dl[hl])\w+ (\w+) \(", text, re.M)
        STORAGE.extend([chip[name].Q for name in names] for chip in (dut.user_project, dut.peer))
        dut._log.info("%d storage cells in each chip start at random values", len(names))
    for chip in STORAGE:
        while chip:
            chip.pop().value = Deposit(random.getrandbits(1))


async def power_up(dut, ppm=0, link=0):
    while CLOCKS:
        CLOCKS.pop().stop()
    # even periods, so that both halves of the clock are whole picoseconds
    for clk, period in ((dut.clk, CLOCK_PS), (dut.peer_clk, CLOCK_PS * (1 + ppm / 1e6))):
        CLOCKS.append(Clock(clk, 2 * round(period / 2), "ps"))
        CLOCKS[-1].start()
    dut.link.value = link
    dut.rst_n.value = dut.peer_rst_n.value = 0
    settle(dut)
    if GATES:
        dut.wake.value = random.getrandbits(32) | 1
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = dut.peer_rst_n.value = 1
    await ClockCycles(dut.clk, 10)
    if not link:
        CLOCKS.pop().stop()         # the second chip only takes part when it is linked
    return Chip(dut.spi, dut.uo_out), Chip(dut.peer_spi, dut.peer_uo)


@cocotb.test()
async def host_port(dut):
    chip, _ = await power_up(dut)
    rng = random.Random(1)
    assert await chip.read(CONTROL, 12) == [0x4C50]
    assert await chip.status() == {"halted": 0, "out": 0, "in": 0, "busy": 0}
    code = [rng.randrange(65536) for _ in range(40)]
    data = [rng.randrange(65536) for _ in range(40)]
    await chip.write(PROGRAM, 472, code)
    await chip.write(DATA, 984, data)
    assert await chip.read(PROGRAM, 472, 40) == code
    assert await chip.read(DATA, 984, 40) == data
    # a full mailbox keeps its word and reports the second one as lost
    await chip.write(MAILBOX, 2, [0x1234])
    await chip.write(MAILBOX, 2, [0x5678])
    assert (await chip.status())["in"] == 0b0100
    assert await chip.read(CONTROL, 3) == [2]
    await chip.write(CONTROL, 3, [2])
    assert await chip.read(CONTROL, 3) == [0]
    await chip.load(2, "again: in r0\n not r0 r0\n out r0\n jmp again")
    await chip.run(0b0100)
    assert await chip.receive(2) == 0x1234 ^ 0xFFFF
    await chip.send(2, 0xBEEF)
    assert await chip.receive(2) == 0xBEEF ^ 0xFFFF


@cocotb.test()
async def instructions(dut):
    """Arithmetic, branches, calls, memory and the timer, on a thread other than 0."""
    chip, _ = await power_up(dut)
    await chip.load(
        3,
        """
        ldi r0 200
        ldih r0 1           ; 456
        ldi r1 100
        mov r2 r0
        add r2 r1
        out r2              ; 556
        sub r1 r0
        out r1              ; -356
        br negative less
        ldi r3 0
        out r3
less:   call square
        out r0
        ldi r3 5
        ldi r1 0
loop:   addi r1 3
        dbnz r3 loop
        out r1              ; 15
        ldi r2 100
        st r1 r2 +
        st r0 r2
        ldi r2 100
        ld r3 r2 1
        out r3
        ld r3 r2
        out r3              ; 15
        time r0
        ldi r1 10
        timer set r1
        wait timer
        time r2
        sub r2 r0
        out r2              ; 10 units of 16 clocks
        pin 5 low
        pins r0
        wait pin 5 0
        pins r0
        ldi r1 32
        and r0 r1
        out r0              ; 0
        pin 5 release
        halt
square: shl r0 2
        swap r0
        ret
        """,
    )
    await chip.run(0b1000)
    want = [556, -356 & 0xFFFF, 0x2007, 15, 0x2007, 15, 10, 0]
    got = [await chip.receive(3) for _ in want]
    assert 10 <= got[6] <= 11      # the timer counts units of 16 clocks
    got[6] = 10
    assert got == want, f"{got} instead of {want}"
    assert (await chip.status())["halted"] == 0b1000


def random_thread(rng, n, origin, size):
    """Words of a program that always ends: any arithmetic, forward branches, calls of one short
    subroutine, timers, its own signal, and loads and stores inside its own quarter of the memory."""
    def simple():
        rd, rs = rng.randrange(4), rng.randrange(4)
        return rng.choice([
            lambda: 7 << 12 | rd << 10 | rs << 8 | rng.randrange(12) << 4 | rng.randrange(16),
            lambda: 7 << 12 | rd << 10 | rs << 8 | rng.randrange(12) << 4 | rng.randrange(16),
            lambda: 6 << 12 | rd << 10 | rng.randrange(4) << 8 | rng.randrange(256),
            lambda: 10 << 12 | rd << 10 | 6 << 6,                        # stat
        ])()

    code = [14 << 12 | origin + 5, simple(), simple(), simple(), 14 << 12 | 2 << 10]
    for rd in range(4):
        code += [6 << 12 | rd << 10 | rng.randrange(256), 6 << 12 | rd << 10 | 1 << 8 | rng.randrange(256)]
    while len(code) < size - 24:
        kind, reg = rng.randrange(8), rng.randrange(4)
        if kind < 3:
            code.append(simple())
        elif kind == 3:                                                  # forward, over or into what follows
            branch = rng.choice([4 << 12 | rng.choice([0, 1, 2, 3, 4, 8, 9, 11, 12 + n]) << 8,
                                 5 << 12 | rng.randrange(16) << 8, 12 << 12 | reg << 10])
            skip = rng.randrange(1, 4)
            code += [branch | skip] + [simple() for _ in range(skip - 1)]
        elif kind == 4:
            code.append(14 << 12 | 1 << 10 | origin + 1)
        elif kind == 5:
            code += [6 << 12 | reg << 10 | rng.randrange(4), 14 << 12 | 3 << 10 | reg, 11 << 12 | 1 << 10]
        elif kind == 6:
            code += [15 << 12 | 4 << 8 | n, 11 << 12 | 2 << 10 | n]
        else:                                                            # the address first, then up to four uses
            code += [6 << 12 | reg << 10 | rng.randrange(180), 6 << 12 | reg << 10 | 1 << 8 | n]
            for _ in range(rng.randrange(1, 5)):
                rd = rng.randrange(4)
                load = rng.randrange(2)
                code.append((8 if load else 9) << 12 | rd << 10 | reg << 8 | rng.randrange(2) << 7 | rng.randrange(64))
                if load and rd == reg:
                    break
    for keep in range(1, 4):                                             # leave the registers in memory
        code += [7 << 12 | (keep & 3) << 10 | 5 << 4]
    code += [6 << 12 | 252, 6 << 12 | 1 << 8 | n]
    code += [9 << 12 | keep << 10 | keep for keep in range(1, 4)] + [15 << 12]
    return code


@cocotb.test()
async def random_threads(dut):
    """Four random programs at once leave the same data memory as the independent model."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from model.letterpress import Letterpress

    chip, _ = await power_up(dut)
    for seed in range(rounds(8)):
        rng = random.Random(seed)
        data = [rng.randrange(65536) for _ in range(1024)]
        code = []
        for n in range(4):
            code += random_thread(rng, n, 128 * n, 128)
            assert len(code) <= 128 * (n + 1)
            code += [15 << 12] * (128 * (n + 1) - len(code))
        starts = [0, 128, 256, 384]
        model = Letterpress()
        model.program[:], model.data[:] = code, data
        for n, start in enumerate(starts):
            model.write(3, 4 + n, start)
        model.run(15)
        while not all(thread.halted for thread in model.threads):
            model.step()
            assert model.clocks < 50000
        await chip.run(0)
        await chip.write(PROGRAM, 0, code)
        await chip.write(DATA, 0, data)
        await chip.write(CONTROL, 4, starts)
        await chip.run(15)
        while (await chip.status())["halted"] != 15:
            pass
        got = await chip.read(DATA, 0, 1024)
        wrong = [(k, hex(g), hex(w)) for k, (g, w) in enumerate(zip(got, model.data)) if g != w]
        assert not wrong, f"seed {seed}: {len(wrong)} words differ, first {wrong[:4]}"
        changed = sum(a != b for a, b in zip(data, got))
        dut._log.info(f"seed {seed}: {changed} words written, {model.clocks} clocks")


def random_voice(rng, n):
    """A random alphabet and table on the two pins of thread n. A letter lasts 12 clocks or more."""
    length, clocks = rng.choice([(12, 1), (16, 1), (6, 2), (8, 2), (4, 4), (10, 2), (3, 5), (8, 3.7), (16, 1.6)])
    letters = [("0", "x"), ("1", "x")]
    for _ in range(6):
        again = rng.randrange(4) == 0
        letters.append(rng.choice(letters) if again else
                       tuple("".join(rng.choices("00111x", k=length)) for _ in range(2)))
    table = []
    for state in range(16):
        take = int(state == 15 or rng.randrange(4) != 0)        # a row that takes no bit moves on, so spelling ends
        zero, after = rng.randrange(8), rng.randrange(16) if take else state + 1
        table.append((zero, after, rng.randrange(8), rng.randrange(16), 1) if take else (zero, after, zero, after, 0))
    pins = (2 * n, 2 * n + 1)
    return alphabet.voice(
        length, letters, table, rate=round(65536 / clocks) % 65536, most=rng.choice([0, 1, 2, 15]), track=False,
        drain=(rng.randrange(2), rng.randrange(2)), msb=rng.randrange(2), crc_inv=rng.randrange(2), say=pins, hear=pins,
        poly=rng.getrandbits(32), mask=rng.choice([0xFFFFFFFF, rng.getrandbits(32)]), mute=(rng.randrange(8),),
    )


VOICE_COMMON = p.LOADER + """
feed:   ld r0 r2 +
        putl r0
        ld r0 r2 +
        puth r0
        ret
heard:  getl r0
        st r0 r3 +
        geth r0 pop
        st r0 r3 +
said:   stat r0
        st r0 r3 +
        wear r0
        st r0 r3 +
        crcl r0
        st r0 r3 +
        crch r0
        st r0 r3 +
        ret
"""


@cocotb.test()
async def random_voices(dut):
    """Random alphabets on four voices at once. The wires and the results must match the model."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from model.letterpress import Letterpress

    chip, _ = await power_up(dut)
    dut.pull.value = 0xFF
    plain = [alphabet.voice(8, [("0", "x"), ("1", "x")], alphabet.PLAIN, say=(2 * n, 15), hear=(2 * n, 15)) for n in range(4)]
    for seed in range(rounds(6)):
        rng = random.Random(seed)
        code, names = assemble(VOICE_COMMON)
        data, starts, plan = [0] * 1024, [], []
        for n in range(4):
            base = 256 * n
            data[base : base + 59] = plain[n]
            data[base + 64 : base + 123] = random_voice(rng, n)
            data[base + 128 : base + 160] = [rng.randrange(65536) for _ in range(32)]
            # every register of the voice gets a known value first, with a plain alphabet
            lines = [p.BEGIN, f"ldi r2 128\nldih r2 {n}\nldi r3 160\nldih r3 {n}", "state 0\ncrczero",
                     "hunt 2 0\ncall feed\nspell 32 x\ngetl r0 pop\nwait voice", p.BEGIN.replace("&255", "+64&255"),
                     f"ldi r2 130\nldih r2 {n}\nldi r3 160\nldih r3 {n}"]
            kinds = []
            for _ in range(12):
                lines.append(f"state {rng.randrange(16)}\ncrc {rng.randint(1, 32)}\ncall feed")
                bits, say = rng.randint(1, 32), " ".join(str(rng.randrange(8)) for _ in range(rng.randint(1, 3)))
                kind, text = rng.choice([
                    ("heard", f"spell {bits} x"), ("heard", f"spell {bits} x crc"), ("heard", f"spell {bits} x sendcrc"),
                    ("heard", f"say {say} x"), ("said", f"spell {bits} crc"), ("said", f"say {say}\nspell {bits} crc"),
                ])
                kinds.append(kind)
                lines.append(f"{text}\nwait voice\ncall {kind}")
            words, _ = assemble("\n".join(lines + ["halt"]), len(code), {**names, "BASE": base})
            starts.append(len(code))
            plan.append(kinds)
            code += words
        model = Letterpress()
        model.program[: len(code)], model.data[:] = code, data
        for n, start in enumerate(starts):
            model.write(3, 4 + n, start)
        model.run(15)
        while not all(thread.halted for thread in model.threads):
            model.step(0x1F00 | model.levels & 0xFF)
            assert model.clocks < 200000
        await chip.run(0)
        await chip.write(PROGRAM, 0, code)
        await chip.write(DATA, 0, data)
        await chip.write(CONTROL, 4, starts)
        await chip.run(15)
        while (await chip.status())["halted"] != 15:
            pass
        got = await chip.read(DATA, 0, 1024)
        legal = 0
        for n, kinds in enumerate(plan):
            at = 256 * n + 160
            for k, kind in enumerate(kinds):
                size = 6 if kind == "heard" else 4
                a, b = got[at : at + size], model.data[at : at + size]
                # after a bad letter the sender may already have moved on, so its CRC is not defined
                keep = size - 2 if kind == "heard" and b[2] >> 15 else size
                legal += keep == size
                assert a[:keep] == b[:keep], (
                    f"seed {seed} thread {n} command {k} {kind}: chip {[hex(x) for x in a]}, model {[hex(x) for x in b]}")
                at += size
        dut._log.info(f"seed {seed}: {legal} of 48 commands without a bad letter, {model.clocks} clocks")


def random_alphabet(rng, lengths):
    length = rng.choice(lengths)
    letters = [tuple("".join(rng.choices("00111x" if wire == 0 else "01x", k=length)) for wire in range(2)) for _ in range(8)]
    table = []
    for state in range(16):
        take = int(state == 15 or rng.randrange(5) != 0)
        zero, after, one = rng.randrange(8), rng.randrange(16) if take else state + 1, rng.randrange(8)
        table.append((zero, after, one, rng.randrange(16), 1) if take else (zero, after, zero, after, 0))
    return length, letters, table


def random_ear(rng, n):
    """A random alphabet to hear on the pins of voice n, its bursts, and the levels on its two wires."""
    length, letters, table = random_alphabet(rng, [6, 6, 7, 8, 10, 12, 16])
    mask = rng.choice([0xFFFFFFFF, 0xFFFFFFFF, rng.getrandbits(32) | rng.getrandbits(32)])
    mute = rng.choice([(), (), (rng.randrange(8),)])
    config = alphabet.voice(
        length, letters, table, most=rng.choice([0, 1, 2, 3, 5]), track=rng.randrange(5) > 0, msb=rng.randrange(2),
        hear=(2 * n, 2 * n + 1), poly=rng.getrandbits(32), mask=mask, mute=mute, calm=rng.choice([0, 0, 1, 2, 3, 5, 12, 15]),
    )

    def distance(drawn, quiet):
        return sum(c != "x" and mask >> (16 * w + length - 1 - k) & 1 and int(c) != quiet >> w & 1
                   for w in (0, 1) for k, c in enumerate(drawn[w]))
    # A quiet line must not look like a letter, or HUNT would end before the burst.
    gap, quiet = max((min(distance(d, q) for i, d in enumerate(letters) if i not in mute), q) for q in range(4))
    if gap == 0:
        return random_ear(rng, n)

    code, wave = [], []
    for k in range(EARS):
        state = first = rng.randrange(16)
        sync = rng.randrange(3) == 0
        lead = rng.randint(4, 12) if sync else rng.randint(1, 3)        # letters before the table begins
        said = [rng.randrange(8) for _ in range(lead)]
        for _ in range(110):
            zero, after, one, other, take = table[state]
            bit = take and rng.randrange(2)
            said.append(one if bit else zero)
            state = other if bit else after
        noise = rng.choice([0, 0, 0.02, 0.1])
        burst = []
        for letter in said:
            ticks = [sum((rng.randrange(2) if c == "x" else int(c)) << w for w, c in enumerate(pair)) for pair in zip(*letters[letter])]
            if rng.random() < noise:
                ticks.pop(rng.randrange(length))
            if rng.random() < noise:
                again = rng.randrange(len(ticks))
                ticks.insert(again, ticks[again])
            if rng.random() < noise:
                ticks[rng.randrange(len(ticks))] ^= rng.randint(1, 3)
            burst += ticks
        wave.append(([quiet] * 300 + burst[: rng.choice([600, 1200, 1700])] + [quiet] * EAR_CLOCKS)[:EAR_CLOCKS])
        # At least 100 clocks for each command, so that the next one is always queued in time.
        least = min(32, -(-100 // length))
        reads = []
        for _ in range(2):
            bits = rng.randint(least, 32)
            reads.append(rng.choice([f"read {bits}", f"read {bits} crc", f"read {bits} crc", f"read {bits} raw"]))
        if sync:
            reads[0] = f"sync {said[lead - 2]} {said[lead - 1]}"
        hunt = 1 << said[0 if sync else lead - 1] | rng.choice([0, 0, 1 << rng.randrange(8)])
        code.append(f"""
        wait pin 8 1
        ldi r0 {EAR_WATCH // 16 & 255}
        ldih r0 {EAR_WATCH // 16 >> 8}
        timer set r0 watch
        crc {rng.randint(1, 32)}
        state {first}
        hunt {hunt} {rng.randrange(min(gap, 4))}
        {reads[0]}
        {reads[1]}
        call heard
        br bad over
        call heard
        br bad over
        wear r0
        st r0 r3 +
        crcl r0
        st r0 r3 +
        crch r0
        st r0 r3 +
over:   abort
        ldi r3 {64 + 9 * (k + 1)}
        ldih r3 {n}
        wait pin 8 0
""")
    return config, code, wave


EARS, EAR_CLOCKS, EAR_WATCH = 4, 6000, 5000
EAR_COMMON = p.LOADER + """
heard:  getl r0
        st r0 r3 +
        geth r0 pop
        st r0 r3 +
        stat r0
        st r0 r3 +
        ret
"""


@cocotb.test()
async def random_ears(dut):
    """HUNT, SYNC and READ with and without tracking, on random alphabets with shaken edges and
    wrong ticks. Four voices hear at once and must report the same as the model."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from model.letterpress import Letterpress

    strobe = dut.__getattr__("in")
    good = total = replaced = raced = 0
    wrong = []
    for seed in range(rounds(4)):
        chip, _ = await power_up(dut)
        rng = random.Random(seed)
        code, names = assemble(EAR_COMMON)
        data, starts, waves = [0] * 1024, [], []
        for n in range(4):
            config, bursts, wave = random_ear(rng, n)
            base = 256 * n
            data[base : base + 59] = config
            waves.append(wave)
            lines = p.BEGIN + f"ldi r3 64\nldih r3 {n}\n"
            for k, text in enumerate(bursts):
                lines += text.replace("over", f"over{k}")
            words, _ = assemble(lines + "halt", len(code), {**names, "BASE": base})
            starts.append(len(code))
            code += words
        assert len(code) <= 512, len(code)
        model = Letterpress()
        model.program[: len(code)], model.data[:] = code, data
        for n, start in enumerate(starts):
            model.write(3, 4 + n, start)
        quiet = sum(wave[0][0] << 2 * n for n, wave in enumerate(waves))
        strobe.value, dut.ext_o.value, dut.ext_oe.value = 0x1E, quiet, 0xFF
        await chip.run(0)
        await chip.write(PROGRAM, 0, code)
        await chip.write(DATA, 0, data)
        await chip.write(CONTROL, 4, starts)
        await chip.run(15)
        await Timer(40, "us")
        model.run(15)
        for _ in range(2400):
            model.step(0x1E00 | quiet)
        came = [[[] for _ in range(EARS)] for _ in range(4)]      # clocks at which the model gives its results
        locked = [[None] * EARS for _ in range(4)]                # and at which its HUNT ends
        for k in range(EARS):
            for n, thread in enumerate(model.threads):
                def report(*args, told=came[n][k], plain=type(thread.voice).report, voice=thread.voice):
                    told.append(model.now)
                    return plain(voice, *args)
                thread.voice.report = report
            for c in range(EAR_CLOCKS):
                levels = sum(wave[k][c] << 2 * n for n, wave in enumerate(waves))
                high = c < EAR_CLOCKS - 200
                await FallingEdge(dut.clk)
                strobe.value, dut.ext_o.value = 0x1E | high, levels
                model.step(0x1E00 | high << 8 | levels)
                for n, thread in enumerate(model.threads):
                    if locked[n][k] is None and thread.voice.locked:
                        locked[n][k] = model.now
        assert all(thread.halted for thread in model.threads)
        while (await chip.status())["halted"] != 15:
            pass
        got = await chip.read(DATA, 0, 1024)
        for n in range(4):
            loose = False                                      # bits of a command that only one of the two ran
            for k in range(EARS):
                at = 256 * n + 64 + 9 * k
                a, b = got[at : at + 9], model.data[at : at + 9]
                size = 9
                close = len(came[n][k]) > 1 and came[n][k][1] - came[n][k][0] < 40
                if close and b[5] >> 15 and not b[2] >> 15 and a[2] >> 15:
                    # The second result replaced the first before the program had read it.
                    replaced += 1
                    a[3:6], b[:6], b[3:6] = a[:3], [*a[:3], *b[3:6]], b[3:6]
                elif close and a[5] >> 15 and not a[2] >> 15 and b[2] >> 15:
                    replaced += 1                              # or before the model had
                    b[3:6], a[:6] = b[:3], [*b[:3], *a[3:6]]
                elif (b[2] >> 15 and a[2] >> 15 and locked[n][k] is not None and came[n][k]
                      and came[n][k][0] - locked[n][k] < 40
                      and [*a[:2], a[2] & 0x8FC7] != [*b[:2], b[2] & 0x8FC7]):
                    # The letter right after HUNT was bad while the second command was on its way.
                    # One of the two drops that command, the other runs it and hears a bad letter too.
                    # It can read a letter or two before that, in the few clocks until the program looks.
                    if max(a[2] >> 6 & 63, b[2] >> 6 & 63) > 4:
                        wrong.append(f"seed {seed} voice {n} burst {k}: chip {a[2]:#x} and model {b[2]:#x} after a bad letter")
                    raced += 1
                    a[:3] = b[:3]
                    loose = True
                if loose:
                    # They stay in the receive register, which is not cleared between commands.
                    a[0], a[1], a[3], a[4] = b[0], b[1], b[3], b[4]
                for j in (0, 3):
                    total += 1
                    # busy and waiting depend on the moment at which the program looks
                    a[j + 2], b[j + 2] = a[j + 2] & 0x8FC7, b[j + 2] & 0x8FC7
                    if b[j + 2] >> 15:
                        size = j + 3
                        if b[j + 2] & 7 == 7 and a[j + 2] & 0x8007 == 0x8007:
                            a[j : j + 3] = b[j : j + 3]        # an ended watch gives no data and no bit count
                        break
                    good += 1
                if a[:size] != b[:size]:
                    wrong.append(f"seed {seed} voice {n} burst {k}: chip {[hex(x) for x in a]}, model {[hex(x) for x in b]}")
        dut._log.info(f"seed {seed}: {good} of {total} commands without a bad letter so far, {replaced} results replaced unread, {raced} bad at once")
    dut.ext_oe.value, strobe.value = 0, 0x1F
    assert not wrong, "\n".join(wrong[:20])


# One round of `random_ticks`: the clocks begin, the watch ends what still runs, the programs note
# their results, and the wires take the levels of the next round.
ROUNDS, TICKS_FROM, TICKS_TO, WATCH_AT, ROUND_OVER, ROUND_NEXT, ROUND = 4, 400, 2400, 2608, 2900, 3300, 3500
TICK_COMMON = p.LOADER + """
feed:   ld r0 r2 +
        putl r0
        ld r0 r2 +
        puth r0
        ret
heard:  getl r0
        st r0 r3 +
        geth r0 pop
        st r0 r3 +
        stat r0
        st r0 r3 +
        ret
fresh:  br break old
        ret
old:    wait break
        ret
close:  timer set r0
        abort
        wear r0
        st r0 r3 +
        crcl r0
        st r0 r3 +
        crch r0
        st r0 r3 +
        ldi r0 0
        br break flag
        jmp note
flag:   ldi r0 1
note:   st r0 r3 +
        ret
"""


def random_clock(rng, least):
    """The levels of one clock wire in a round, its edges, and a wire that breaks between them."""
    level, at = rng.randrange(2), TICKS_FROM
    wave, edges = [level] * ROUND, []
    slow = least + rng.choice([0, 3, 20])
    while at < TICKS_TO:
        level ^= 1
        wave[at:] = [level] * (ROUND - at)
        edges.append((at, level))
        at += rng.randint(120, 200) if rng.randrange(25) == 0 else rng.randint(least, slow)
    breaks, at = [0] * ROUND, TICKS_FROM
    for _ in range(rng.choice([0, 0, 1, 2])):
        # six clocks or more from every edge of the clock, in a short gap or in a pause
        room = [(a, b) for (a, _), (b, _) in zip(edges, edges[1:]) if b - a >= 12 and a > at]
        pauses = [(a, b) for a, b in room if b - a >= 120]
        if not room:
            break
        a, b = rng.choice(pauses if pauses and rng.randrange(2) else room)
        rise = rng.randint(a + 6, b - 6)
        at = rise + rng.randint(1, 60)
        breaks[rise:at] = [1] * (at - rise)
    return wave, edges, breaks


def clear_letters(rng, length):
    """Eight letters that differ from each other in three ticks or more."""
    letters = []
    while len(letters) < 8:
        new = tuple("".join(rng.choices("01", k=length)) for _ in range(2))
        if all(sum(a != b for a, b in zip("".join(new), "".join(old))) > 2 for old in letters):
            letters.append(new)
    return letters


class Ticker:
    """A voice with its ticks from a wire: what it is set to, its program, and the wires it hears."""

    def __init__(self, rng, n, clocks):
        self.rng, self.n = rng, n
        self.says = rng.randrange(2) == 0
        self.clock = 0 if self.says else rng.randrange(2)          # the fast clock is only for ears
        self.source = rng.choice(["rise", "fall", "both"])
        self.own_break = not self.says and self.source != "both" and rng.randrange(2) == 0
        breaks = rng.randrange(4) != 0
        if self.says:
            self.config = random_voice(rng, n)
            length = (self.config[49] & 15) + 1
            if length >= 6 and rng.randrange(4):                   # letters that cannot be taken for each other
                for i, drawn in enumerate(clear_letters(rng, length)):
                    self.config[4 * i : 4 * i + 4] = alphabet.letter(*drawn, length)
        else:
            self.length, self.letters, self.table = random_alphabet(rng, [2, 3, 4, 6, 8, 12, 16])
            if self.length >= 6 and rng.randrange(4):
                self.letters = clear_letters(rng, self.length)
            self.config = alphabet.voice(
                self.length, self.letters, self.table, rate=rng.getrandbits(16), most=rng.choice([0, 1, 2, 3, 5]),
                track=rng.randrange(4) == 0, msb=rng.randrange(2), hear=(2 * n, 2 * n + 1), poly=rng.getrandbits(32),
                mute=rng.choice([(), (), (rng.randrange(8),)]),
            )
        self.config[49] |= ("rate", "rise", "fall", "both").index(self.source) << 11
        self.config[53] = (9 + self.clock | rng.randrange(16) << 4 | breaks << 14 | self.own_break << 15
                           | (2 * n + rng.randrange(2) if self.own_break else 11 + self.clock) << 10)
        self.code, self.waves = [], []
        for k in range(ROUNDS):
            commands = self.say(k) if self.says else self.hear(*clocks[k][self.clock][:2])
            self.code.append(f"""
        wait pin 8 1
        ldi r0 {WATCH_AT // 16 & 255}
        ldih r0 {WATCH_AT // 16 >> 8}
        timer set r0 watch
        call fresh
        {commands}
over:   wait pin 8 0
        ldi r3 {64 + 10 * k + 6}
        ldih r3 {n}
        call close
        ldi r3 {64 + 10 * (k + 1)}
        ldih r3 {n}
""".replace("over", f"over{k}"))

    def say(self, k):
        rng, lines = self.rng, []
        if k == 0 or rng.randrange(2):                             # else it goes on from where it was
            lines.append(f"state {rng.randrange(16)}\ncrc {rng.randint(1, 32)}")
        both = []
        for _ in range(2):
            bits, text = rng.choice([rng.randint(1, 8), rng.randint(1, 32)]), " ".join(str(rng.randrange(8)) for _ in range(rng.randint(1, 3)))
            both.append(rng.choice([f"spell {bits}", f"spell {bits} crc", f"spell {bits} sendcrc", f"say {text}"]))
            echo = rng.randrange(2)
            lines.append(f"call feed\n{both[-1]}{' x' if echo else ''}")
            both[-1] = echo
        for k in range(sum(both)):
            lines.append("call heard\nbr bad over")
        return "\n".join(lines)

    def hear(self, wave, edges):
        rng, length = self.rng, self.length
        first = state = rng.randrange(16)
        said = [rng.randrange(8) for _ in range(rng.randint(1, 3))]
        found = said[-1]
        while len(said) * length < len(edges):
            zero, after, one, other, take = self.table[state]
            bit = take and rng.randrange(2)
            said.append(one if bit else zero)
            state = other if bit else after
        symbols = [sum((rng.randrange(2) if c == "x" else int(c)) << w for w, c in enumerate(pair))
                   for letter in said for pair in zip(*self.letters[letter])]
        if rng.randrange(3) == 0:
            symbols[rng.randrange(len(edges))] ^= rng.randint(1, 3)
        taken = [(at, level) for at, level in edges if self.source == "both" or level == (self.source == "rise")]
        lows = [(a, b) for (a, level), (b, _) in zip([(0, wave[0]), *edges], edges) if level == 0]
        wires, before = [symbols[0]] * ROUND, TICKS_FROM - 100
        for (at, _), symbol in zip(taken, symbols):
            if self.own_break:                                     # data may only move while the clock is low
                room = [low for low in lows if low[1] <= at]
                change = rng.randint(max(room[-1][0], before), room[-1][1]) if room else 0
            else:
                change = rng.randint(before + 1, at)
            wires[change:] = [symbol] * (ROUND - change)
            before = at
        if self.own_break:
            for (a, _), (b, _) in zip(edges, edges[1:]):
                if b - a >= 120:                                   # a break if the clock is high, nothing if it is low
                    one = rng.randint(a + 6, a + 50)
                    two = rng.choice([b - 6, rng.randint(one + 1, b - 6)])
                    for c in range(one, two):
                        wires[c] ^= 3
        self.waves.append(wires)
        lines = [f"crc {rng.randint(1, 32)}\nstate {first}"]
        lines.append(f"hunt {1 << found | rng.choice([0, 0, 1 << rng.randrange(8)])} {rng.randrange(3)}")
        lines.append(rng.choice([f"read {rng.randint(1, 32)}{rng.choice(['', ' crc', ' crc', ' raw'])}", f"sync {rng.randrange(8)} {rng.randrange(8)}"]))
        return "\n".join(lines + ["call heard\nbr bad over"])


@cocotb.test()
async def random_ticks(dut):
    """Voices that take their ticks from a wire, with breaks in between. Their wires at every edge
    of that clock, their results, check sums and break flags must match the model."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from model.letterpress import Letterpress

    strobe, wrong = dut.__getattr__("in"), []
    seen = dict(results=0, good=0, wires=0, breaks=0, unread=0)
    dut.pull.value = 0xFF
    for seed in range(rounds(8)):
        chip, _ = await power_up(dut)
        rng = random.Random(seed)
        clocks = [(random_clock(rng, 12), random_clock(rng, rng.choice([3, 4, 6]))) for _ in range(ROUNDS)]
        voices = [Ticker(rng, n, clocks) for n in range(4)]
        code, names = assemble(TICK_COMMON)
        data, starts = [0] * 1024, []
        for n, voice in enumerate(voices):
            data[256 * n : 256 * n + 59] = voice.config
            data[256 * n + 128 : 256 * n + 192] = [rng.randrange(65536) for _ in range(64)]
            lines = p.BEGIN + f"ldi r2 128\nldih r2 {n}\nldi r3 64\nldih r3 {n}\n"
            words, _ = assemble(lines + "".join(voice.code) + "halt", len(code), {**names, "BASE": 256 * n})
            starts.append(len(code))
            code += words
        assert len(code) <= 512, len(code)
        model = Letterpress()
        model.program[: len(code)], model.data[:] = code, data
        for n, start in enumerate(starts):
            model.write(3, 4 + n, start)

        ears = sum(3 << 2 * n for n, voice in enumerate(voices) if not voice.says)

        def wires(k, c):
            """The strobe and the five inputs, and the levels on the wires that the test drives."""
            (a, _, x), (b, _, y) = clocks[k]
            return (1 if 0 <= c < ROUND_OVER else 0) | a[c] << 1 | b[c] << 2 | x[c] << 3 | y[c] << 4, sum(
                voice.waves[k][c] << 2 * n for n, voice in enumerate(voices) if not voice.says)

        up, low = wires(0, 0)
        strobe.value, dut.ext_o.value, dut.ext_oe.value = up & 0x1E, low, ears
        await chip.run(0)
        await chip.write(PROGRAM, 0, code)
        await chip.write(DATA, 0, data)
        await chip.write(CONTROL, 4, starts)
        await chip.run(15)
        await Timer(40, "us")
        model.run(15)
        for _ in range(2400):
            model.step((up & 0x1E) << 8 | model.levels & 0xFF & ~ears | low)
        events = [[[] for _ in range(ROUNDS)] for _ in range(4)]   # clocks of the results and breaks in the model
        for k in range(ROUNDS):
            for n, thread in enumerate(model.threads):
                def report(*args, told=events[n][k], plain=type(thread.voice).report, voice=thread.voice):
                    told.append(model.clocks)
                    return plain(voice, *args)
                thread.voice.report = report
            due = [{at for at, _ in clocks[k][i][1]} | {WATCH_AT - 40} for i in (0, 1)]
            flags = [False] * 4
            for c in range(ROUND):
                up, low = wires(k, c) if c < ROUND_NEXT or k + 1 == ROUNDS else wires(k + 1, 0)
                if c >= ROUND_OVER:
                    up &= 0x1E
                await FallingEdge(dut.clk)
                for n, voice in enumerate(voices):
                    if voice.says and c in due[voice.clock]:
                        levels, driven = model.outputs()
                        want = levels >> 2 * n & driven >> 2 * n & 3, driven >> 2 * n & 3
                        on = int(dut.uio_oe.value) >> 2 * n & 3
                        got = int(dut.uio_out.value) >> 2 * n & on, on
                        seen["wires"] += 1
                        if got != want:
                            wrong.append(f"seed {seed} voice {n} round {k} clock {c}: wires {got}, model {want}")
                strobe.value, dut.ext_o.value = up, low
                model.step(up << 8 | model.levels & 0xFF & ~ears | low)
                for n, thread in enumerate(model.threads):
                    if thread.voice.brk and not flags[n]:
                        events[n][k].append(model.clocks)
                    flags[n] = thread.voice.brk
        assert all(thread.halted for thread in model.threads), [hex(thread.pc) for thread in model.threads]
        while (await chip.status())["halted"] != 15:
            pass
        got = await chip.read(DATA, 0, 1024)
        for n in range(4):
            for k in range(ROUNDS):
                at = 256 * n + 64 + 10 * k
                a, b = got[at : at + 10], model.data[at : at + 10]
                for j in (2, 5):                                   # busy and waiting depend on when the program looks
                    a[j], b[j] = a[j] & 0x8FC7, b[j] & 0x8FC7
                    seen["results"] += b[j] != 0
                    seen["good"] += b[j] != 0 and not b[j] >> 15
                    if a[j] & b[j] & 0x8007 == 0x8007:             # a break or the watch: only the letter is defined
                        a[j - 2 : j + 1] = b[j - 2 : j + 1]
                if b[2] >> 15 or b[5] >> 15:                       # wear counts for a command that ended well
                    a[6] = b[6]
                seen["breaks"] += b[9]
                soon = [y - x for x, y in zip(events[n][k], events[n][k][1:]) if 1 < y - x < 48]
                if soon:                                           # gone before the program had read it, on one side or on both
                    seen["unread"] += 1
                    a[:6] = b[:6]
                if a != b:
                    wrong.append(f"seed {seed} voice {n} round {k}: chip {[hex(x) for x in a]}, model {[hex(x) for x in b]}")
        dut._log.info(f"seed {seed}: {seen}")
    dut.ext_oe.value, strobe.value = 0, 0x1F
    assert not wrong, f"{len(wrong)} differences\n" + "\n".join(wrong[:20])
    assert GATES or min(seen.values()) > 0 and seen["unread"] * 8 < seen["results"], seen


@cocotb.test()
async def nothing_waits_for_ever(dut):
    """A listening command on a silent wire ends when the watch timer runs out."""
    chip, _ = await power_up(dut)
    await chip.write(DATA, 0, p.uart(1e6, rx=10))
    await chip.load(
        0,
        p.BEGIN
        + """
        ldi r0 20
        timer set r0 watch
        hunt 1 1
        read 8
        getl r0 pop
        br good wrong
        ldi r0 77
        out r0
        timer set r0        ; the voice works again
        hunt 1 1
        read 8
        geth r0 pop
        shr r0 8
        out r0
wrong:  halt
        """,
        {"BASE": 0},
    )
    await chip.run(1)
    assert await chip.receive(0) == 77
    await uart_byte(dut.__getattr__("in"), 2, 0x5A, 1000)
    assert await chip.receive(0, 20) == 0x5A


async def uart_byte(pins, bit, byte, ns):
    """An ordinary UART transmitter. It shares nothing with the chip."""
    for level in [0, *(byte >> k & 1 for k in range(8)), 1]:
        value = int(pins.value)
        pins.value = value | 1 << bit if level else value & ~(1 << bit)
        await Timer(ns, "ns")


@cocotb.test()
async def four_protocols(dut):
    """10BASE-T, USB low speed, UART and I2C at once between two chips with other clocks.

    SEEDS repeats it with other data and clock offsets up to 1.5 percent."""
    for seed in range(rounds(1)):
        rng = random.Random(seed)
        ppm = rng.randrange(-15000, 15001) if seed else 2500
        dut._log.info(f"seed {seed}, clock offset {ppm} ppm")
        await link_test(dut, rng, ppm)


async def link_test(dut, rng, ppm):
    a, b = await power_up(dut, ppm=ppm, link=1)
    words = lambda data: [data[i] | data[i + 1] << 8 for i in range(0, len(data), 2)]
    frame = bytes(rng.randrange(256) for _ in range(60))
    payload = bytes([255, 255, 0, 126, *(rng.randrange(256) for _ in range(4))])
    text = [rng.randrange(256) for _ in range(5)]
    token = 5 | 1 << 7
    token |= crc5(token) << 11
    # alphabets and data, 256 words for each thread
    await a.write(DATA, 0, p.ethernet(tx=(8, 9)))
    await a.write(DATA, 64, words(frame))
    await b.write(DATA, 0, p.ethernet(rx=(8, 9)))
    for chip in (a, b):
        await chip.write(DATA, 256, p.usb_low_speed(0, 1))
        await chip.write(DATA, 512, p.uart(115200, tx=10 if chip is a else 15, rx=10))
    await b.write(DATA, 320, words(payload))
    await a.write(DATA, 768, p.i2c_controller(2, 3))
    await b.write(DATA, 768, p.i2c_target(2, 3))
    size = []
    for chip, code in (
        (a, (p.ETH_TX, p.USB_HOST, p.UART_TX, p.I2C_CONTROLLER)),
        (b, (p.ETH_RX, p.USB_DEVICE, p.UART_RX, p.I2C_TARGET)),
    ):
        for n, source in enumerate(code):
            names = dict(BASE=256 * n, WORDS32=15, TOKEN=token, SCL=2, SDA=3, FIRST=0x5A, SECOND=0xC3)
            size.append(await chip.load(n, source, names))
    dut._log.info(f"program words {size}")
    reel = await keep.start(dut)
    await b.run(15)
    await Timer(30, "us")
    await a.run(15)
    heard = []
    for byte in text:
        await a.send(2, byte)
        heard.append(await b.receive(2))
    assert heard == text
    assert [await a.receive(3) & 255 for _ in range(2)] == [0x5A, 0xC3]
    assert await b.receive(0) == 64
    got = b"".join(w.to_bytes(2, "little") for w in await b.read(DATA, 64, 32))
    assert got == frame + zlib.crc32(frame).to_bytes(4, "little")
    assert await a.receive(1) == 256 + 64 + 5
    assert await b.receive(1) >> 8 == 0xD2      # the device heard the ACK
    pid, rest = await b.read(DATA, 336, 2)
    assert (pid >> 8, rest) == (0x69, token), f"{pid:04x} {rest:04x}"
    got = b"".join(w.to_bytes(2, "little") for w in await a.read(DATA, 320, 5))
    assert got == payload + crc16_usb(payload).to_bytes(2, "little")
    assert [await a.read(CONTROL, 3), await b.read(CONTROL, 3)] == [[0], [0]]
    assert dut.clash.value == 0
    await keep.stop(dut, reel, "four_protocols", [
        keep.uart(keep.sent(10), 115200, text),
        keep.i2c(2, 3, [[(0x50 << 1 | 1, True), (0x5A, True), (0xC3, False)]]),
        keep.usb(0, 1, ["IN ADDR 5 EP 1", keep.data_packet("DATA1", payload), "ACK"]),
    ])


@cocotb.test()
async def model_peer(dut):
    """The same four protocols with the chip on one side and the independent model on the other,
    in both directions. Nothing of src/ is on both ends of a wire."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from model.letterpress import Letterpress

    words = lambda data: [data[i] | data[i + 1] << 8 for i in range(0, len(data), 2)]
    to_bytes = lambda data: b"".join(w.to_bytes(2, "little") for w in data)
    for seed in range(rounds(2)):
        rng = random.Random(seed)
        chip_first = seed % 2 == 0                # the chip is the sender, host and controller
        ppm = rng.randrange(-10000, 10001)
        dut._log.info(f"seed {seed}, the chip {'starts' if chip_first else 'answers'}, model clock {ppm} ppm")
        chip, _ = await power_up(dut)
        dut.peer_rst_n.value = 0
        dut.pull.value = 0xFE
        frame = bytes(rng.randrange(256) for _ in range(60))
        payload = bytes([255, 255, 0, 126, *(rng.randrange(256) for _ in range(4))])
        text = [rng.randrange(256) for _ in range(5)]
        token = 5 | 1 << 7
        token |= crc5(token) << 11
        sides = []
        for first in (True, False):
            data = [0] * 1024
            blocks = {
                0: p.ethernet(tx=(8, 9)) if first else p.ethernet(rx=(8, 9)),
                256: p.usb_low_speed(0, 1), 512: p.uart(115200, tx=10 if first else 15, rx=10),
                768: p.i2c_controller(2, 3) if first else p.i2c_target(2, 3),
                (64 if first else 320): words(frame) if first else words(payload),
            }
            for at, block in blocks.items():
                data[at : at + len(block)] = block
            code, labels = assemble(p.LOADER)
            starts = []
            sources = (p.ETH_TX, p.USB_HOST, p.UART_TX, p.I2C_CONTROLLER) if first else (p.ETH_RX, p.USB_DEVICE, p.UART_RX, p.I2C_TARGET)
            for n, source in enumerate(sources):
                names = dict(BASE=256 * n, WORDS32=15, TOKEN=token, SCL=2, SDA=3, FIRST=0x5A, SECOND=0xC3, teach=labels["teach"])
                starts.append(len(code))
                code += assemble(source, len(code), names)[0]
            sides.append((code, data, starts))
        mine, its = sides if chip_first else sides[::-1]
        await chip.write(PROGRAM, 0, mine[0])
        await chip.write(DATA, 0, mine[1])
        await chip.write(CONTROL, 4, mine[2])
        model = Letterpress()
        model.program[: len(its[0])], model.data[:] = its[0], its[1]
        for n, start in enumerate(its[2]):
            model.write(3, 4 + n, start)

        async def beat():
            period = round(CLOCK_PS * (1 + ppm / 1e6))
            while True:
                await Timer(period, "ps")
                levels, driven = model.step(int(dut.uo_out.value) >> 2 << 8 & 0x1F00 | int(dut.bus.value))
                dut.ext_o.value, dut.ext_oe.value = levels & 255, driven & 255
                dut.__getattr__("in").value = levels >> 8 & 31

        running = cocotb.start_soon(beat())

        async def model_word(n):
            while model.threads[n].outbox is None:
                await Timer(1, "us")
            return model.read(2, n)

        async def model_send(n, word):
            while model.threads[n].inbox is not None:
                await Timer(1, "us")
            model.write(2, n, word)

        if chip_first:
            model.run(15)
            await Timer(30, "us")
            await chip.run(15)
            say, hear, sender, target = chip.send, model_word, chip.receive, model_word
        else:
            await chip.run(15)
            await Timer(30, "us")
            model.run(15)
            say, hear, sender, target = model_send, chip.receive, model_word, chip.receive
        heard = []
        for byte in text:
            await say(2, byte)
            heard.append(await hear(2))
        assert heard == text
        assert [await sender(3) & 255 for _ in range(2)] == [0x5A, 0xC3]
        assert await target(0) == 64
        assert await sender(1) == 256 + 64 + 5
        assert await target(1) >> 8 == 0xD2
        chip_data = await chip.read(DATA, 0, 512)
        first, second = (chip_data, model.data) if chip_first else (model.data, chip_data)
        assert to_bytes(second[64:96]) == frame + zlib.crc32(frame).to_bytes(4, "little")
        assert (second[336] >> 8, second[337]) == (0x69, token)
        assert to_bytes(first[320:325]) == payload + crc16_usb(payload).to_bytes(2, "little")
        running.cancel()
        dut.ext_oe.value, dut.__getattr__("in").value = 0, 0x1F


@cocotb.test()
async def spi_controller(dut):
    """Against a plain shift register device, all four modes."""
    for mode in range(4):
        chip, _ = await power_up(dut)
        reel = await keep.start(dut)
        await chip.write(DATA, 0, p.spi_controller(mode, 4, 5, 6, 2.5e6))
        await chip.load(0, p.SPI_CONTROLLER, {"BASE": 0, "CS": 7})
        device = cocotb.start_soon(spi_device(dut, mode, 0x1234ABCD))
        await chip.run(1)
        await chip.send(0, 0xC0DE)
        await chip.send(0, 0x8001)
        back = [await chip.receive(0), await chip.receive(0)]
        assert await device == 0xC0DE8001, f"mode {mode}"
        assert back == [0x1234, 0xABCD], f"mode {mode}: {back}"
        assert dut.clash.value == 0
        await keep.stop(dut, reel, "spi_controller", [keep.spi(4, 5, 6, 7, mode, 16, [0xC0DE, 0x8001], [0x1234, 0xABCD])])


async def spi_device(dut, mode, answer, width=32):
    """Written from the SPI timing diagrams: changes on one edge and samples on the other."""
    sample_on = mode in (0, 3)          # the level after the sampling edge
    bus, heard, sent = dut.bus, 0, 0
    level = lambda pin: int(bus.value) >> pin & 1
    while level(7):
        await Timer(5, "ns")
    assert level(4) == mode >> 1, "the clock must idle at its polarity"

    def drive():
        nonlocal sent
        bit = answer >> (width - 1 - sent) & 1 if sent < width else 0
        dut.ext_oe.value, dut.ext_o.value = 1 << 6, bit << 6
        sent += 1

    if mode in (0, 2):
        drive()
    count, old = 0, level(4)
    while count < width:
        await Timer(5, "ns")
        now = level(4)
        if now != old:
            if now == sample_on:
                heard = heard << 1 | level(5)
                count += 1
            else:
                await Timer(15, "ns")   # output delay of the device
                drive()
        old = now
    while not level(7):
        await Timer(5, "ns")
    dut.ext_oe.value = 0
    return heard


@cocotb.test()
async def spi_target(dut):
    """Against a controller that follows the timing diagrams, all four modes."""
    for mode, mhz in ((0, 4), (1, 1.6), (2, 4), (3, 1.6)):
        chip, _ = await power_up(dut)
        dut.pull.value = 0xFE if mode >> 1 else 0xEE     # the idle level of the clock
        await chip.write(DATA, 0, p.spi_target(mode, 4, 5, 6, 7))
        await chip.write(DATA, 64, [0xEF40, 0x1800])
        await chip.load(0, p.spi_target_program(mode), {"BASE": 0, "CS": 7, "SCK": 4})
        await chip.run(1)
        await Timer(40, "us")
        reel = await keep.start(dut)
        for command in (0x9F, 0x06):
            got = await spi_master(dut, mode, command << 24, 32, round(500 / mhz))
            assert got & 0xFFFFFF == 0xEF4018, f"mode {mode}: {got:08x}"
            assert await chip.receive(0) & 255 == command, f"mode {mode}"
        # The first byte of each answer leaves while the command arrives, so it may be anything.
        await keep.stop(dut, reel, "spi_target", [keep.spi(4, 5, 6, 7, mode, 8, [0x9F, 0, 0, 0, 0x06, 0, 0, 0], [None, 0xEF, 0x40, 0x18] * 2)])
        dut.ext_oe.value = 0
    dut.pull.value = 0xFE


async def spi_master(dut, mode, word, width, half):
    idle, late = mode >> 1, mode & 1
    heard = 0

    def put(cs, clock, data):
        dut.ext_oe.value = 0b10110000
        dut.ext_o.value = cs << 7 | data << 5 | clock << 4

    put(0, idle, word >> width - 1 & 1 if not late else 0)
    await Timer(2000, "ns")
    for k in range(width - 1, -1, -1):
        bit = word >> k & 1
        if late:
            put(0, 1 - idle, bit)
            await Timer(half, "ns")
            heard = heard << 1 | int(dut.bus.value) >> 6 & 1
            put(0, idle, bit)
            await Timer(half, "ns")
        else:
            put(0, idle, bit)
            await Timer(half, "ns")
            heard = heard << 1 | int(dut.bus.value) >> 6 & 1
            put(0, 1 - idle, bit)
            await Timer(half, "ns")
    put(0, idle, 0)
    await Timer(half, "ns")
    put(1, idle, 0)
    await Timer(3000, "ns")
    return heard


def crc5(value):
    r = 0x1F
    for i in range(11):
        top = (r >> 4) ^ (value >> i & 1)
        r = (r << 1 & 0x1F) ^ (5 if top else 0)
    return int(f"{r ^ 0x1F:05b}"[::-1], 2)


def crc16_usb(data):
    r = 0xFFFF
    for x in data:
        r ^= x
        for _ in range(8):
            r = (r >> 1) ^ (0xA001 if r & 1 else 0)
    return r ^ 0xFFFF
