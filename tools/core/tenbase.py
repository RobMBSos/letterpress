# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""10BASE-T station. Four resident threads share 800 words between RX and TX."""

from alphabet import PLAIN, voice
from programs import ethernet


def words(data):
    """The first octet goes in the low half."""
    return [int.from_bytes(data[i:i+2], "little") for i in range(0, len(data), 2)]


def packet(frame):
    if not 14 <= len(frame) <= 1514:
        raise ValueError("give the MAC header and data, without FCS")
    return [len(frame)] + words(frame)


def credits(head, seq, tx_start=1024):
    """Write both to DATA[189:191] after consuming up to (head, seq)."""
    if not 224 <= tx_start <= 1024 or not 224 <= head < max(tx_start, 225):
        raise ValueError("head outside the receive ring")
    return [(seq + 16) & 65535, (head if head != 224 else tx_start) - 1]


def config(address, multicast=None, filtering=True, tx=(8, 9), rx=(8, 9), broken=False,
           seed=None, tx_start=1024):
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
    memory[187:191] = [tx_start, 0, *credits(224, 0, tx_start)]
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
        ; Count the first slot while computing the backoff.
        ldi r0 192
        timer set r0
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
        time r3
        br zero retry
        ldi r0 192
        ldi r2 255
slot:   wait timer
        timer add r0
        dbnz r2 step
        say 2 3
        time r3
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
    recheck = "br flag2 blocked" if sense else ""
    save = """
        ldi r0 59
        st r1 r0
        ldi r2 0
        st r2 r0 1
        st r2 r0 2
        st r2 r0 4
        ldi r0 123
        st r2 r0
""" if sense else ""
    # Keep sending link pulses through deferral. At most two pulse
    # deadlines per order, even if the carrier keeps interrupting the gap.
    blocked = """
blocked:
        ; Only TX clears the carrier latch, before starting a fresh gap.
        wait flag 2
        time r0
        sub r0 r3
        shr r0 12
        addi r0 -15
        br nonzero defer
        say 2 3
        wait voice
        time r3
        ldi r0 123
        ld r0 r0
        mov r0 r0
        br nonzero timeout
        ldi r0 123
        st r0 r0
        jmp defer
timeout:
        ldi r0 3
        not r0
        jmp failed
""" if sense else ""
    check_link = """
        ldi r0 192
        ld r0 r0
        mov r0 r0
        br zero failed
""" if sense else ""
    collision = "br flag2 jam" if sense else ""
    # Wait for the last queued data command before committing to FCS.
    fcs = """
        putl r0
        br flag2 jam
        spell 16 sendcrc
        putl r0
        br flag2 jam
        spell 16 sendcrc
""" if sense else "spell 32 sendcrc"
    # PUTL waits for the final half of the FCS to leave the queue.
    # Its 16 bits span 24 slots. Preload jam, decide
    # near the end and leave enough time to queue either JAM or TP_IDL.
    fcs_check = """
        ldi r0 85
        ldih r0 85
        putl r0
        puth r0
        ldi r0 17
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
        in r1
        {save}
        jmp load_frame
invalid:
        ldi r0 2
        not r0
        out r0
        jmp restart
        {blocked}
load_frame:
        ; Check every attempt before enabling the transmitter.
        mov r0 r1
        shr r0 10
        br nonzero invalid
        ldi r0 187
        ld r0 r0
        mov r0 r0
        br zero invalid
        cmp r1 r0
        br negative invalid
        ld r2 r1 +
        mov r0 r2
        br negative invalid
        ldi r0 14
        cmp r2 r0
        br negative invalid
        ldi r0 234
        ldih r0 5
        cmp r0 r2
        br negative invalid
        mov r0 r2
        addi r0 1
        shr r0 1
        add r0 r1
        addi r0 -1
        shr r0 10
        br nonzero invalid
defer:  {recheck}
        ldi r0 38
        timer set r0
        wait timer
        {check_link}
        crc 32
        ldi r0 0x55
        ldih r0 0x55
        putl r0
        puth r0
        ; Keep the deferral deadline in r3 until the last possible check.
        {recheck}
        spell 32
        ldi r3 60
        sub r3 r2
        br negative enough
        jmp ready
enough: ldi r3 0
ready:  putl r0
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
        {fcs}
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
    """Filter six bytes in scratch. Publish only after CRC and capacity checks."""
    source = """
        ldi r1 64
        call teach
        state 0
hunt:   abort
        crc 32
        ldi r3 187
        ldi r0 0
        st r0 r3 1
        timer set r0
        hunt 3 1
        sync 1 1
        ; While HUNT listens, the queued SYNC keeps READ here. No
        ; buffer is held. After lock allow a full preamble for SYNC,
        ; then renew a shorter watch while bytes arrive.
        read 16 crc
        ldi r0 31
        timer set r0 watch
        getl r0 pop
        br bad hunt
        ldi r0 24
        timer set r0 watch
        ; Mark busy before sampling the split. Zero never permits a store.
        st r3 r3 1
        ld r0 r3
        st r0 r3 1
        ldi r1 224
        cmp r1 r0
        br negative enabled
        ldi r0 0
enabled: ld r1 r3 2
        ld r2 r3 15
        cmp r1 r2
        br nonzero room
        ldi r0 0
room:   st r0 r3 20
        read 16 crc
        geth r0 pop
        br bad hunt
        st r0 r3 16
        ld r1 r3 8
        xor r1 r0
        ld r2 r3 11
        xor r2 r0
        read 16 crc
        geth r0 pop
        br bad hunt
        st r0 r3 17
        ld r3 r3 9
        xor r3 r0
        or r1 r3
        ldi r3 187
        ld r3 r3 12
        xor r3 r0
        or r2 r3
        ldi r3 187
        ldi r0 24
        timer set r0 watch
        read 32 crc
        geth r0 pop
        br bad hunt
        read 32 crc
        st r0 r3 18
        ld r3 r3 10
        xor r3 r0
        or r1 r3
        br zero accept
        ldi r3 187
        ld r3 r3 13
        xor r3 r0
        or r2 r3
        br zero accept
        ldi r3 187
        ld r1 r3 7
        mov r1 r1
        br zero accept
        ld r1 r3 16
        ld r2 r3 17
        and r1 r2
        and r1 r0
        not r1
        br zero accept
        ; Read to the actual end, even on a foreign destination. A
        ; second HUNT here could take payload bytes for a new frame.
        ldi r1 0
        not r1
        mov r3 r1
        jmp body
accept: ldi r2 187
        ld r1 r2 20
        mov r1 r1
        br nonzero space
        ldi r3 0
        jmp body
space:  ld r1 r2 14
        ld r3 r2 3
        ld r0 r2 16
        call store
        ld r0 r2 17
        call store
        ld r0 r2 18
        call store
body:
"""
    # Two queued 32-bit reads give the thread time to copy the header.
    # Stay ahead of the matcher, then return to 16 bits for the tail.
    for width in (32, 16, 16):
        # A bad letter can replace the result between the two halves.
        # It also cancels the queued read. Check both snapshots.
        source += f"""
        ldi r0 24
        timer set r0 watch
        getl r0
        br bad reject
        call store
        geth r0 pop
        br bad reject
        call store
        read {width} crc
"""
    return source + """
        ldi r2 18
more:   ldi r0 24
        timer set r0 watch
        geth r0 pop
        br bad end
        call store
        addi r2 2
        ldi r0 238
        ldih r0 5
        cmp r0 r2
        br negative reject
        ; Another read is already in flight. If it ended on TP_IDL,
        ; keep its result. Restarting here can hear the fall to silence
        ; as an extra zero and overwrite the end of a good frame.
        br busy ahead
        ; With no active read only STAT bit 13 guarantees a result.
        stat r0
        shl r0 2
        br negative more
        jmp reject
ahead:  read 16 crc
        jmp more
reject: jmp hunt
end:    bl 7 reject
        br crcbad reject
        stat r3
        shl r3 4
        shr r3 10
        br zero full
        addi r3 -8
        br nonzero reject
        addi r2 1
        mov r1 r1
        br negative full
        br zero full
        shr r0 8
        ldi r3 190
        ld r3 r3
        call store
full:   ldi r3 192
        ldi r0 64
        cmp r2 r0
        br negative reject
        ldi r0 238
        ldih r0 5
        cmp r0 r2
        br negative reject
        ld r0 r3
        signal 0
        mov r0 r0
        br zero reject
        mov r1 r1
        br negative reject
        br zero drop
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
drop:   ldi r3 191
        ld r0 r3
        addi r0 1
        st r0 r3
        jmp hunt

        ; r1 points to the next word. r3 is one before the consumer.
        ; On exhaustion latch zero. Foreign frames use -1 for both.
store:  cmp r1 r3
        br zero stop
        st r0 r1 +
        ldi r0 188
        ld r0 r0
        cmp r1 r0
        br nonzero done
        ldi r1 224
done:   ret
stop:   mov r1 r1
        br negative done
        ldi r1 0
        ldi r3 0
        ret
"""


def monitor(carrier=10):
    """Mark sustained activity for carrier sense. Qualify pulses on either polarity."""
    # P10 follows the wire. Latch even a short hit while TX is queued,
    # and keep setting the flag if TX clears it during sustained carrier.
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
hold:   signal 2
        br busy hold
        pin {carrier} low
        jmp next_mark
"""


def link():
    """A coarse tick is 1024 timer ticks plus polling latency, about 275 us."""
    # Check time before flags even under a flood of pulses. Each WAIT
    # consumes a flag already seen set, with this thread its only reader.
    return """
        ldi r3 192
        ldi r1 220
        time r0
poll:   time r2
        sub r2 r0
        shr r2 10
        br zero events
        time r0
        ld r2 r3 14
        addi r2 -9
        br zero age
        addi r2 10
        st r2 r3 14
age:    ldi r2 220
        cmp r1 r2
        br zero events
        addi r1 1
        cmp r1 r2
        br nonzero events
        ldi r2 0
        st r2 r3
events: br flag0 frame
        br flag1 pulse
        br flag3 reverse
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
