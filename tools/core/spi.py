# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""SPI controller and target for 60 MHz Letterpress."""

from math import ceil

from alphabet import PLAIN, voice


def pack(values, bits=8, lsb=False):
    """Two data words per duplex controller word, high part first."""
    result = []
    for value in values:
        if not 0 <= value < 1 << bits:
            raise ValueError("SPI data width")
        aligned = value if lsb else value << (32 - bits)
        result.extend((aligned >> 16, aligned & 65535))
    return result


def unpack(words, bits=8, lsb=False):
    result = []
    for i in range(0, len(words), 2):
        value = words[i] << 16 | words[i+1]
        result.append((value >> (32 - bits) if lsb else value) & ((1 << bits) - 1))
    return result


def config(mode=0, bits=8, lsb=False, hz=15000000, select=0, lead=0, tail=0, idle=0,
           sck=0, mosi=1, miso=2, broken=False):
    """Delays in ns. Round SCK down to an integer number of clocks per quarter."""
    if mode not in range(4) or bits not in range(4, 33) or select not in range(3):
        raise ValueError("mode, word width or select")
    if not 1000 <= hz <= 15000000:
        raise ValueError("SPI clock")
    quarter = ceil(15000000 / hz)
    # With a fractional tick a quarter can be one clock shorter than the
    # average. Give CPHA=0 three eighths for setup and leave one at idle.
    if mode in (0, 2) and 65536 % quarter:
        clock = "00011110" if mode == 0 else "11100001"
        sample = 4
    else:
        clock = ("0110", "1100", "1001", "0011")[mode]
        sample = 2 - (mode & 1)
    ticks = len(clock)
    rate = (65536 * ticks // (4 * quarter)) & 65535
    drawings = [(clock, str(b ^ int(broken))) for b in (0, 1)] + [(str(mode >> 1), "1")]
    words = voice(ticks, drawings, PLAIN, rate=rate, most=0, track=False, msb=not lsb,
                  say=(sck, mosi), hear=(15, miso), mask=1 << (16 + sample), mute=(2,))
    half = ceil(ticks * 32768 / (rate or 65536))
    for delay in (idle, lead, tail):
        wait = 1 + ceil(max(half, delay * .06) / 16)
        if wait > 32767:
            raise ValueError("delay")
        words.append(wait)
    return words + [select + 1, bits - 3]


def controller(selects=(3, 4, 5)):
    """One configuration per select, any number of in-place RAM blocks per transfer."""
    a, b, c = selects
    if len(set(selects)) != 3:
        raise ValueError("three distinct selects")
    source = f"""
        pin {a} high
        pin {b} high
        pin {c} high
command:
        in r1
        call teach
        say 2
        mov r3 r1
        in r1
        in r2
        wait voice
        ld r0 r3
        timer set r0
        ld r0 r3 3
        wait timer
        dbnz r0 second
        pin {a} low
        jmp lead
second: dbnz r0 third
        pin {b} low
        jmp lead
third:  pin {c} low
lead:   ld r0 r3 1
        timer set r0
        wait timer
word:   ld r0 r1
        puth r0
        ld r0 r1 1
        putl r0
        ld r0 r3 4
"""
    for n in range(4, 33):
        source += f"""
        dbnz r0 size{n}
        spell {n} x
        jmp got
size{n}:
"""
    return source + f"""
got:    geth r0
        st r0 r1 +
        getl r0 pop
        st r0 r1 +
        dbnz r2 word
        mov r0 r1
        br negative more
        ld r0 r3 2
        timer set r0
        wait timer
        pin {a} high
        pin {b} high
        pin {c} high
        out r1
        jmp command
more:   out r1
        in r1
        in r2
        jmp word
"""


def target_config(mode=0, sck=0, mosi=1, miso=2, cs=3, broken=False):
    """Advance the output after each sample. CS rising aborts the voice in hardware."""
    if mode not in range(4):
        raise ValueError("mode")
    drawings = [("0", "x"), ("1", "x")]
    return voice(1, drawings[::-1] if broken else drawings, PLAIN, most=0,
                 track=False, msb=True, ticks="rise" if mode in (0, 3) else "fall",
                 tick_pin=sck, lag=0, brk=("rise", cs), say=(miso, 15),
                 hear=(mosi, 15), mask=1) + [0] * 5


def reverse(x):
    return int(f"{x & 255:08b}"[::-1], 2)


def outgoing(values, lsb=False):
    return [(reverse(x) if lsb else x) << 8 for x in values]


def incoming(words, lsb=False):
    return bytes(reverse(x) if lsb else x & 255 for x in words)


def answers(table, lsb=False):
    return outgoing([table[reverse(i) if lsb else i] for i in range(256)], lsb)


def guard(cs=3, miso=2):
    """Run on a higher thread number. Mask the output whenever CS is high."""
    return f"""
        abort
        ldi r0 {240 + miso}
        ldi r1 255
        cfg r0 50
enable: wait pin {cs} 0
        cfg r1 50
        wait pin {cs} 1
        cfg r0 50
        jmp enable
"""


def target(style="stream", cs=3):
    """Keep the next byte queued while shifting this byte, except for a lookup."""
    if style not in ("receive", "stream", "command", "delayed", "packed"):
        raise ValueError("target style")
    receive = style == "receive"
    issue = {"receive": "read 8", "packed": "spell 16 x"}.get(style, "spell 8 x")
    preload = "" if receive else """
        ldih r2 3
        ld r0 r2
        puth r0
"""
    # Test the sticky CS flag on both sides of each issue. If it raced
    # a command, abort first and discard any result from a partial byte.
    queue = f"""
        mov r2 r1
        addi r2 1
        {preload}
        br break end
        {issue}
        br break end
"""
    pop = """
        mov r2 r1
        ldih r2 2
        getl r0 pop
        br bad end
        st r0 r2
"""
    advance = """
        addi r1 1
        st r1 r3 59
"""
    source = f"""
        ldi r1 0
        call teach
        ldi r3 0
        ldi r1 0
        st r1 r3 59
        st r1 r3 60
select: mov r2 r1
        {preload}
        wait pin {cs} 0
        br break end
        {issue}
        br break end
"""
    if style in ("command", "delayed"):
        if style == "delayed":
            source += queue
        source += pop + """
        ldih r0 1
        ld r0 r0
        puth r0
        br break counted
        spell 8 x
        br break counted
""" + advance
        if style == "delayed":
            source += pop + advance
    cleanup = ""
    if style in ("command", "delayed"):
        cleanup = """
counted:
        abort
        addi r1 1
        st r1 r3 59
        jmp released
"""
    if style == "packed":
        pop = pop.replace("br bad end", "br bad partial")
        # A cut leaves the number of good bits and the receive shift register.
        # Each select occupies an integral number of ring words. DATA 62
        # records the end count of the last odd select, DATA 63 its sequence.
        cleanup = """
partial:
        stat r3
        shl r3 4
        shr r3 10
        addi r3 -8
        mov r3 r3
        br negative short
        br zero odd
align:  shr r0 1
        dbnz r3 align
odd:    shl r0 8
        st r0 r2
        addi r1 1
        st r1 r3 62
        ld r0 r3 60
        addi r0 1
        st r0 r3 63
        st r1 r3 59
short:  ldi r3 0
"""
    return source + "stream:\n" + queue + pop + advance + "jmp stream\n" + cleanup + """
end:    abort
released:
        wait break
        ld r0 r3 60
        addi r0 1
        st r0 r3 60
        jmp select
"""


def flash_config(mode=0, jedec=b"\xef\x40\x14", ident=b"\xef\x13", **pins):
    """DATA 0..67. Storage starts at 512, one byte per word."""
    if mode not in (0, 3) or len(jedec) != 3 or len(ident) != 2:
        raise ValueError("flash mode or ID")
    return target_config(mode, **pins) + [
        jedec[0] << 8 | jedec[1], jedec[2] << 8 | 255,
        ident[0] << 8 | ident[1], ident[1] << 8 | ident[0],
    ]


def flash(cs=3, flag=0):
    """Flash front end. Collect a page privately until CS rises on a byte boundary."""
    return f"""
        ldi r1 0
        call teach
        ldi r3 0
select: ldi r1 64
        ld r0 r1 +
        puth r0
        ld r0 r1
        putl r0
        wait pin {cs} 0
        read 8
        br break finish
        ; Prepare ID and status while the opcode arrives. Start the
        ; address speculatively so even its first bit cannot be missed.
        ld r2 r3 59
        ldi r1 0x9a
        ldi r0 3
        cmp r2 r0
        br nonzero armed
        ldih r1 255
armed:  shl r2 8
        br break finish
        read 24
        br break finish
        getl r0 pop
        br bad finish
        ldih r0 0
        addi r0 -5
        br zero status
        cmp r0 r1
        br zero jedec
        mov r1 r1
        br negative finish
        addi r0 5
        ldi r1 0x90
        cmp r0 r1
        br zero device
        ldi r1 3
        cmp r0 r1
        br zero normal
        ldi r1 11
        cmp r0 r1
        br zero fast
        ldi r1 6
        cmp r0 r1
        br zero enable
        ldi r1 4
        cmp r0 r1
        br zero disable
        mov r2 r2
        br zero finish
        ldi r1 2
        cmp r0 r1
        br zero address
        ldi r1 32
        cmp r0 r1
        br zero address
finish: wait break
        abort
        jmp select

jedec:  abort
idloop: br break finish
        spell 24
        jmp idloop

status: abort
again:  puth r2
        br break finish
        spell 8 x
        br break finish
        getl r0 pop
        br bad finish
        ld r2 r3 59
        shl r2 8
        jmp again

device: getl r0 pop
        br bad finish
        ldi r1 1
        and r0 r1
        addi r0 66
        ld r0 r0
        puth r0
pair:   br break finish
        spell 16
        jmp pair

        ; A 0B dummy lets us queue the first response during that byte.
fast:   ldi r2 0
        ldih r2 2
        br break finish
        read 8
        br break finish
        getl r1 pop
        br bad finish
        or r1 r2
        jmp output

normal: ldi r2 0
        ldih r2 2
        getl r1 pop
        br bad finish
        or r1 r2
        ld r0 r1 +
        shl r0 8
        puth r0
        br break finish
        spell 8 x
        br break finish
        or r1 r2
output: ld r0 r1 +
        shl r0 8
        puth r0
        br break finish
        spell 8 x
        or r1 r2
        br break finish
        getl r0 pop
        br bad finish
        jmp output

address:
        getl r1 pop
        br bad finish
        shl r1 7
        shr r1 7
        ldi r2 0
        ldih r2 2
        or r1 r2
        st r1 r3 60
        ldi r2 0
        addi r0 -2
        br nonzero erase
        ldih r1 1
page:   br break commit
        read 8
        br break commit
        getl r0 pop
        br bad partial
        st r0 r1 +
        ldih r1 1
        addi r2 1
        jmp page
partial:
        stat r0
        shl r0 4
        shr r0 10
        br nonzero finish
commit: mov r2 r2
        br zero finish
        st r2 r3 61
        jmp launch

enable: ldi r2 2
        jmp exact
disable:
        ldi r2 0
        jmp exact
erase:  ldi r2 1
exact:  br break accepted
        read 8
        br break accepted
        getl r0 pop
        br good finish
        stat r0
        shl r0 4
        shr r0 10
        br nonzero finish
accepted:
        mov r0 r2
        addi r0 -1
        br zero sector
        st r2 r3 59
        jmp finish
sector: st r0 r3 61
launch: ldi r0 3
        st r0 r3 59
        signal {flag}
        jmp finish
"""


def worker(flag=0):
    """Perform the actual bitwise programming or erase while status stays readable."""
    return f"""
        ldi r3 0
idle:   wait flag {flag}
        ldi r0 0
        ldih r0 2
        timer set r0
        ld r2 r3 61
        mov r2 r2
        br zero erase
        ld r1 r3 60
write:  mov r3 r1
        ldih r3 1
        ld r0 r3
        ld r3 r1
        and r0 r3
        st r0 r1 +
        mov r0 r1
        shl r0 8
        br nonzero step
        ldi r0 0
        ldih r0 1
        sub r1 r0
step:   dbnz r2 write
        jmp done
erase:  ldi r0 255
        ldi r1 0
        ldih r1 2
        mov r2 r1
wipe:   st r0 r1 +
        dbnz r2 wipe
done:   wait timer
        ldi r3 0
        st r3 r3 59
        jmp idle
"""
