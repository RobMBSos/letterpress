# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""10BASE-T station. Four resident threads, one 800-word receive ring."""

from alphabet import PLAIN, voice
from programs import ethernet


def words(data):
    """The first octet goes in the low half."""
    return [int.from_bytes(data[i:i+2], "little") for i in range(0, len(data), 2)]


def packet(frame):
    if not 14 <= len(frame) <= 1514:
        raise ValueError("give the MAC header and data, without FCS")
    return [len(frame)] + words(frame)


def config(address, multicast=None, filtering=True, tx=(8, 9), rx=(8, 9), broken=False,
           seed=None):
    """Write all 224 words at DATA 0 before starting the station."""
    if len(address) != 6 or (multicast is not None and len(multicast) != 6):
        raise ValueError("six octet address")
    memory = [0] * 224
    memory[:59] = ethernet(tx=tx)
    if broken:
        memory[51] ^= 1
    if seed is None:
        a, b, c = words(address)
        seed = (a ^ b ^ c) or 1
    if not 1 <= seed <= 65535:
        raise ValueError("use a nonzero 16-bit backoff seed")
    memory[62] = seed
    memory[64:123] = ethernet(rx=rx)

    # The first three equal signs trigger HUNT. Thirteen clocks later the
    # same samples are at the far end of the window. Idle by then is a pulse.
    def pattern(before, after):
        return tuple(a * 3 + "x" * 10 + b * 3 for a, b in zip(before, after))

    marks = [pattern("xx", sign) for sign in ("10", "01")]
    marks += [pattern(sign, idle) for sign in ("10", "01") for idle in ("00", "11")]
    marks += [pattern("xx", idle) for idle in ("00", "11")]
    detector = voice(16, marks, PLAIN, hear=rx, track=False, most=0)
    detector[49] = 12
    memory[128:187] = detector
    memory[194:201] = [int(filtering), *words(address), *words(multicast or address)]
    memory[201] = 224
    memory[206] = 9  # Saturated age. Nine coarse ticks guarantee eight whole ticks.
    return memory


def _collision():
    # Finish any bytes already in the voice. Jam without sending the FCS.
    # Mask an xorshift16 sample to k bits. One slot is 192 timer ticks.
    return """
jam:    ldi r0 85
        ldih r0 85
        putl r0
        puth r0
jam_ready:
        spell 32
        say 2 2 2
        say 3
        wait voice
        ldi r0 59
        ld r2 r0 1
        addi r2 1
        st r2 r0 1
        addi r2 -16
        br zero exhausted
        ld r2 r0 2
        shl r2 1
        addi r2 1
        shl r2 6
        shr r2 6
        st r2 r0 2
        ld r1 r0 3
        mov r3 r1
        shl r3 7
        xor r1 r3
        mov r3 r1
        shr r3 9
        xor r1 r3
        mov r3 r1
        shl r3 8
        xor r1 r3
        st r1 r0 3
        and r1 r2
        st r1 r0 4
        br zero retry
        ldi r0 192
        timer set r0
        ldi r2 255
slot:   wait timer
        timer add r0
        dbnz r2 step
        say 2 3
        ldi r2 255
step:   dbnz r1 slot
retry:  ldi r0 192
        ld r0 r0
        mov r0 r0
        br zero failed
        ldi r0 59
        ld r1 r0
        jmp load_frame
exhausted:
        ldi r0 0
        not r0
failed: out r0
        jmp restart
"""


def transmit(sense=True):
    """Mailbox word is the RAM address of a packet. Keep sending link pulses while idle."""
    carrier = "br flag2 poll" if sense else ""
    recheck = "br flag2 defer" if sense else ""
    save = """
        ldi r0 59
        st r1 r0
        ldi r3 0
        st r3 r0 1
        st r3 r0 2
        st r3 r0 4
""" if sense else ""
    collision = "br flag2 jam" if sense else ""
    # PUTL waits for the FCS to leave the command queue. At 60 MHz
    # its 32 bits then span 48 instruction slots. Preload jam, decide
    # near the end and leave enough time to queue either JAM or TP_IDL.
    fcs_check = """
        ldi r0 85
        ldih r0 85
        putl r0
        puth r0
        ldi r0 41
tail:   dbnz r0 tail
        br flag2 jam_ready
""" if sense else ""
    # A carrier arriving just before the last FCS bit can be qualified
    # only after the pair has gone idle. A retry is up to the host then.
    final_check = """
        ldi r0 4
guard:  dbnz r0 guard
        br flag2 late_hit
""" if sense else ""
    late_hit = """
late_hit:
        ldi r0 60
        ld r1 r0
        addi r1 1
        st r1 r0
        ldi r0 1
        not r0
        out r0
        jmp restart
""" if sense else ""
    return f"""
        ldi r1 0
        call teach
        state 0
        say 3
restart:
        time r3
        ldi r0 38
        timer set r0
        wait timer
poll:   time r0
        sub r0 r3
        shr r0 12
        addi r0 -15
        br zero pulse
        br in request
        jmp poll
pulse:  say 2 3
        wait voice
        jmp restart

request:
        ldi r0 192
        ld r0 r0
        mov r0 r0
        br zero refuse
        {carrier}
        in r1
        {save}
load_frame:
        ld r2 r1 +
        ldi r3 60
        sub r3 r2
        br negative enough
        jmp defer
enough: ldi r3 0
defer:  {recheck}
        ldi r0 38
        timer set r0
        wait timer
        {recheck}
        crc 32
        ldi r0 0x55
        ldih r0 0x55
        putl r0
        puth r0
        spell 32
        putl r0
        ldih r0 0xd5
        puth r0
        spell 32
body:   ldi r0 2
        cmp r2 r0
        br negative odd
        ld r0 r1 +
        putl r0
        {collision}
        spell 16 crc
        addi r2 -2
        br nonzero body
        jmp padding
odd:    ld r0 r1 +
        putl r0
        {collision}
        spell 8 crc
padding:
        mov r3 r3
        br zero check
        ldi r0 0
        putl r0
pad:    {collision}
        spell 8 crc
        dbnz r3 pad
check:  {collision}
        spell 32 sendcrc
        {fcs_check}
        say 2 2 2
        say 3
        wait voice
        {final_check}
        out r1
        jmp restart
refuse: in r1
        out r0
        jmp poll
        {late_hit}
""" + (_collision() if sense else "")


def receive():
    """Queue each 16-bit read ahead. Publish a descriptor only after FCS and filtering."""
    source = """
        ldi r1 64
        call teach
        state 0
hunt:   abort
        crc 32
        ldi r3 192
        ld r1 r3 9
        hunt 3 1
        sync 1 1
        read 16 crc
        getl r0 pop
        br bad hunt
"""
    # The first three words also go to scratch for the address check.
    for offset in range(11, 14):
        if offset > 11:
            source += f"""
        mov r0 r1
        shr r0 10
        br zero mac{offset}
        ldi r1 224
mac{offset}:
"""
        source += f"""
        read 16 crc
        geth r0 pop
        br bad hunt
        st r0 r3 {offset}
        st r0 r1 +
"""
    source += """
        ldi r2 6
more:   mov r0 r1
        shr r0 10
        br zero ready
        ldi r1 224
ready:  read 16 crc
        geth r0 pop
        br bad end
        st r0 r1 +
        addi r2 2
        ldi r0 238
        ldih r0 5
        cmp r0 r2
        br negative hunt
        jmp more
end:    br crcbad hunt
        stat r3
        shl r3 4
        shr r3 10
        br zero full
        addi r3 -8
        br nonzero hunt
        shr r0 8
        st r0 r1 +
        addi r2 1
full:   ldi r3 192
        ldi r0 64
        cmp r2 r0
        br negative hunt
        ldi r0 238
        ldih r0 5
        cmp r0 r2
        br negative hunt
        ld r0 r3
        signal 0
        mov r0 r0
        br zero hunt
        ld r0 r3 2
        mov r0 r0
        br zero accept
        st r1 r3 15
        ld r0 r3 11
        ld r1 r3 12
        and r0 r1
        ld r1 r3 13
        and r0 r1
        not r0
        br zero matched
"""
    for name, offset, fail in (("own", 3, "group"), ("group", 6, "hunt")):
        source += name + ":\n"
        for k in range(3):
            source += f"""
        ld r0 r3 {11+k}
        ld r1 r3 {offset+k}
        cmp r0 r1
        br nonzero {fail}
"""
        source += "        jmp matched\n"
    # Descriptor address = 208 + (sequence & 15), using signed ADDI.
    # Publish the sequence last so an SPI reader never sees a partial frame.
    return source + """
matched: ld r1 r3 15
accept: mov r0 r1
        shr r0 10
        br zero publish
        ldi r1 224
publish:
        st r1 r3 9
        ld r1 r3 10
        mov r0 r1
        shl r0 12
        shr r0 12
        addi r0 -48
        ldih r0 0
        st r2 r0
        addi r1 1
        st r1 r3 10
        jmp hunt
"""


def monitor(carrier=10):
    """Mark sustained activity for carrier sense. Qualify pulses on either polarity."""
    return f"""
        pin {carrier} low
        ldi r1 128
        call teach
next_mark:
        abort
        hunt 3 0
        read 1 raw
        geth r0 pop
        br bad active
        bl 0 active
        bl 1 active
        bl 2 positive
        bl 3 positive
        bl 4 negative
        bl 5 negative
        jmp next_mark
positive:
        signal 1
        jmp next_mark
negative:
        signal 3
        jmp next_mark
active: signal 2
        pin {carrier} high
        hunt 192 0
        wait voice
        wait flag 2
        pin {carrier} low
        jmp next_mark
"""


def link():
    """A coarse tick is 1024 timer ticks plus polling latency, about 275 us."""
    return """
        ldi r3 192
        ldi r1 220
        time r0
poll:   br flag0 frame
        br flag1 pulse
        br flag3 reverse
        time r2
        sub r2 r0
        shr r2 10
        br zero poll
        time r0
        ld r2 r3 14
        addi r2 -9
        br zero age
        addi r2 10
        st r2 r3 14
age:    ldi r2 220
        cmp r1 r2
        br zero poll
        addi r1 1
        cmp r1 r2
        br nonzero poll
        ldi r2 0
        st r2 r3
        jmp poll
frame:  wait flag 0
        jmp up
pulse:  wait flag 1
        ld r2 r3 14
        addi r2 -9
        br nonzero close
        ldi r2 0
        st r2 r3 14
        st r2 r3 1
        ldi r2 110
        cmp r1 r2
        br negative up
        ldi r1 0
        jmp poll
close:  ldi r2 0
        st r2 r3 14
        jmp poll
up:     ldi r1 0
        ldi r2 1
        st r2 r3
        jmp poll
reverse:
        wait flag 3
        ld r2 r3 1
        addi r2 1
        st r2 r3 1
        jmp poll
"""
