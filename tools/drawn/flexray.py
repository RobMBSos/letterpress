# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""FlexRay 2.1 frames and symbols at 10, 5 or 2.5 Mbit/s: one thread sends and receives on a channel, both run at once.

Pins for each channel: TxD, TxEN and RxD of a bus driver, which is outside. A bit is a letter of six ticks.
Host: writes a frame (header with its check sum, payload) into the data memory and sends its address. It gets a word for
every frame, symbol and error on the bus. Chip: framing, byte start sequences, both check sums, trailing sequence, wakeup
pattern, collision avoidance symbol, and one static frame in every cycle at a fixed time after the frame of another node.
Left out: startup, clock correction from more than one node, slot counting, minislots.
Threads 2 and 3 only check the sum of the header, each with a voice that has no pins.
"""

from alphabet import NONE, rate, voice
from asm import assemble
from programs import BEGIN, LOADER

GOOD, ERROR, SYMBOL, SENT = 0x1000, 0x2000, 0x3000, 0x4000      # what the host gets, [15:12]
CODING, HEADER_SUM, FRAME_SUM, FRAME_END, MISSED = range(1, 6)  # [3:0] of an error
VARS, BUFFERS, FREE = 192, 256, 780     # 32 words for each channel, two buffers of 131 words for each channel, the host
# the words of a channel. The host writes the ones from LEADER to GO
NAMES = {"TIME": 0, "SUM": 1, "BUF": 2, "OTHER": 3, "LOST": 4, "SLOT": 5, "CYC": 6,
         "LEADER": 16, "DELTA": 17, "PERIOD": 18, "ADD": 19, "FRAME": 20, "LIMIT": 21, "GO": 22, "GOOD": GOOD, "ERROR": ERROR, "SYMBOL": SYMBOL, "SENT": SENT}  # fmt: skip

# What depends on the pins of a channel. It is there once for each channel.
CHANNEL = (
    BEGIN
    + """
        ldi r3 V
        ldi r0 0
        st r0 r3 GO
again:  abort
        call seed
idle:   wait pin RX 1   ; high for eleven bits
        ldi r0 IDLE
        time r1
        timer set r0
        wait pin RX 0 timer
        time r2         ; the pin may be high again after a single low bit, so the time tells what ended the wait
        sub r2 r1
        addi r0 -1
        cmp r2 r0
        br negative idle
free:   hunt 1 1        ; a low bit, and after it the high one in front of the first byte
        hunt 2 1        ; waits until the first hunt has begun
        state 0
        ldi r3 V
        ld r0 r3 GO
        mov r0 r0
        br zero loop
        call plan       ; the timer is the slot of this node. r2: 1, or 2 if it is too late for it
        wait pin RX 0 timer
        pins r0
        shl r0 15-RX
        br negative still
        jmp frame
loop:   br in order
        pins r0
        shl r0 15-RX
        br negative high
frame:  read 16 crc     ; has to be there before the first byte begins
        call head
        mov r1 r1
        br nonzero tell
        signal CH
        call body
        mov r1 r1
        br nonzero tell
        call seed       ; while the thread is busy with the report
        ldi r3 V
        call finish
        call report
        wait pin RX 1   ; a dynamic frame may still have its trailing sequence
        jmp free
high:   br busy loop
        jmp again       ; a short pulse has used up the hunts
still:  wait timer
        abort
        call slot
        jmp tell
order:  abort
        in r1
        call obey
tell:   abort
        call seed
        ldi r3 V
        call report
        jmp idle

seed:   timer set r0    ; ends the watch, which would drop all commands
        wait voice
        state 10        ; this row takes bits and says nothing: the check sum gets its seed
        crczero
        ldi r0 SEED&255
        ldih r0 SEED>>8&255
        putl r0
        ldi r0 SEED>>16&255
        ldih r0 SEED>>24
        puth r0
        spell 24 crc
        ret
"""
)

# Both channels call these. r3 has the words of the channel, r1 comes back with the report or zero.
SHARED = """
plan:   ldi r0 1        ; the start of a unit, so that the next three instructions see one time
        timer set r0
        wait timer
        ld r0 r3 SLOT
        time r1
        sub r0 r1
        timer set r0
        ldi r2 1
        mov r0 r0
        br negative gone
        ret
gone:   ldi r2 2
        ret

; ---- the slot of this node: the next one is a period later
slot:   ld r1 r3 SLOT
        ld r0 r3 PERIOD
        add r1 r0
        st r1 r3 SLOT
        ld r0 r3 GO
        addi r0 -1
        st r0 r3 GO
        ld r1 r3 CYC
        mov r0 r1
        addi r0 1
        shl r0 10       ; six bits
        shr r0 10
        st r0 r3 CYC
        addi r2 -1
        br nonzero missed
        ld r3 r3 FRAME
        ld r0 r3 2      ; the cycle is not in the check sum of the header
        shr r0 14
        shl r0 6
        or r0 r1
        shl r0 8
        st r0 r3 2
        mov r1 r3
        jmp send
missed: ldi r1 5
        jmp fault

; ---- an order of the host
obey:   mov r2 r1
        shr r2 10
        br zero send
symbol: ldi r0 63       ; [15:10] times, [6] idle after it, [5:0] low bits in units of three
        and r0 r1
down:   say 0 0 0
        dbnz r0 down
        mov r0 r1
        shl r0 9
        br negative rest
        say 2
        jmp turn
rest:   ldi r0 63
        and r0 r1
up:     say 2 2 2       ; three times as long
        say 2 2 2
        say 2 2 2
        dbnz r0 up
turn:   dbnz r2 symbol
        jmp sent

; ---- sends the frame at r1
send:   ld r0 r1 0
        puth r0
        ld r0 r1 1
        putl r0
        ldi r2 START
begin:  say 0 0 0       ; the start sequence
        dbnz r2 begin
        say 1
        spell 32 crc
        ld r2 r1 1
        shr r2 9
        ld r0 r1 2
        puth r0
        spell 8 crc
        mov r2 r2
        br zero check
        mov r3 r1
word:   ld r0 r3 3
        addi r3 1
        puth r0
        spell 16 crc
        dbnz r2 word
check:  spell 8 sendcrc
        spell 15 sendcrc ; waits until the first byte of the sum has begun
        ldi r0 HOLD
hold:   dbnz r0 hold    ; the register stands still in a byte start sequence, and its last bit is in reach
        crch r0
        shl r0 15
        br zero low
        say 1 0 1       ; the last bit and the frame end. The table would put a byte start sequence after it
        jmp tail
low:    say 0 0 1
tail:   ld r2 r1 2      ; the lower byte: the trailing sequence of a dynamic frame, in units of three bits
        shl r2 8
        shr r2 8
        br zero over
more:   say 0 0 0
        dbnz r2 more
        say 1
over:   say 2
sent:   wait voice
        ldi r1 0
        ldih r1 SENT>>8
        ret

; ---- a frame comes: up to the end of its header
head:   time r0
        st r0 r3 TIME
        ldi r1 WATCH&255
        ldih r1 WATCH>>8
        timer set r1 watch
        read 16 crc     ; waits until the high bit was there
        time r1
        sub r1 r0
        ld r3 r3 BUF
        st r0 r3 +
        read 8 crc
        getl r0 pop
        br bad early
        st r0 r3 +
        getl r1 pop
        br bad coding
        st r1 r3 +
        mov r2 r1
        shr r2 9        ; the words of the payload
        br zero empty
        read 16 crc
        jmp cycle
empty:  read 24 crc
cycle:  getl r0 pop
        br bad coding
        shl r0 8
        st r0 r3 +
        ldi r1 0
        ret
early:  ldi r0 8        ; low for longer than any start sequence: a symbol
        cmp r1 r0
        br negative coding
        ldi r0 0
        ldih r0 SYMBOL>>8
        or r1 r0
        ret
coding: ldi r1 1
fault:  ldih r1 ERROR>>8
        ret

; ---- its payload and the end. One command is always waiting
body:   mov r2 r2
        br zero trail
        addi r2 -1
        br zero final
        read 16 crc
        jmp take
final:  read 24 crc
take:   getl r0 pop
        br bad coding
        st r0 r3 +
        mov r2 r2
        br nonzero body
trail:  FRAME END
        ldi r1 3
        br crcbad fault
        ldi r1 0
        ret

; ---- a whole frame: is it the one that this node follows
finish: ldi r1 2
        ld r0 r3 SUM
        mov r0 r0
        br zero fault
        ld r2 r3 BUF
        ld r0 r2 1
        shl r0 5
        shr r0 5
        ld r1 r3 LEADER
        cmp r0 r1
        br nonzero good
        ld r0 r3 TIME
        ld r1 r3 DELTA
        add r0 r1
        st r0 r3 SLOT
        ld r0 r2 3
        shr r0 8
        ld r1 r3 ADD
        add r0 r1
        shl r0 10
        shr r0 10
        st r0 r3 CYC
        ld r0 r3 LIMIT
        st r0 r3 GO
good:   ldi r1 0
        ldih r1 GOOD>>8
        or r1 r2
        ret

report: br out tellit
        ld r0 r3 LOST
        addi r0 1
        st r0 r3 LOST
        ret
tellit: out r1
        shr r1 12
        addi r1 -1
        br nonzero same
        ld r0 r3 BUF    ; a good frame: the next one goes into the other buffer
        ld r1 r3 OTHER
        st r1 r3 BUF
        st r0 r3 OTHER
same:   ret
"""

# The frame end is a low and a high bit. At 10 Mbit/s the results of three commands come five clocks apart, too fast for
# a thread, so one command hears both bits and tells about the high one only.
FAST_END = """read 2 raw
        geth r0 pop
        br bad coding
        geth r0 pop
        ldi r1 4
        br bad fault
        bnl 1 fault"""
SLOW_END = """read 1 raw
        read 1 raw
        geth r0 pop
        geth r0 pop
        ldi r1 4
        bnl 0 fault
        ldi r0 HALT     ; if the sum had a bad letter, the last result never comes
        timer set r0 watch
        geth r0 pop
        bnl 1 fault"""

SUMS = (
    BEGIN
    + """
        ldi r3 V
again:  wait flag CH
        crczero         ; the length is always the same, so the seed is in the residue
        ld r1 r3 BUF
        ld r0 r1 1
        shl r0 3
        puth r0
        spell 13 crc    ; sync, startup, identifier
        ld r0 r1 2
        puth r0
        spell 16 crc    ; length and nine bits of the sum
        ld r0 r1 3
        puth r0
        spell 2 crc
        wait voice
        ldi r0 1
        br crcok store
        ldi r0 0
store:  st r0 r3 SUM
        jmp again
"""
)


def crc(value, bits, poly, size, register):
    """The register after so many bits, the highest one first (4.5.1)."""
    for k in range(bits - 1, -1, -1):
        out = (register >> size - 1 ^ value >> k) & 1
        register = (register << 1 & (1 << size) - 1) ^ (poly if out else 0)
    return register


FRAME_POLY, SEEDS = 0x5D6DCB, {"A": 0xFEDCBA, "B": 0xABCDEF}
HEADER_POLY, HEADER_SEED = 0x385, 0x01A


def seed(value):
    """24 bits that turn a register of zeros into `value`."""
    for _ in range(24):
        value = (value ^ (FRAME_POLY | 1 << 24) if value & 1 else value) >> 1
    return value


def frame(ident, payload=(), cycle=0, preamble=0, null=0, sync=0, startup=0, trail=0, reserved=0, header_crc=None):
    """The words of a frame to send. `payload` has 0 to 254 bytes, an even number. `trail` is for dynamic frames: the low
    part of the trailing sequence in units of three bits, 1 to 255. The host makes the check sum of the header (4.2.8)."""
    if len(payload) % 2 or len(payload) > 254 or not 0 < ident < 2048 or not 0 <= cycle < 64 or not 0 <= trail < 256:
        raise ValueError("an even number of bytes up to 254, identifier 1 to 2047, cycle 0 to 63, trail 0 to 255")
    first = reserved << 15 | preamble << 14 | (1 - null) << 13 | sync << 12 | startup << 11 | ident
    size = len(payload) // 2
    if header_crc is None:
        header_crc = crc((first & 0x1FFF) << 7 | size, 20, HEADER_POLY, 11, HEADER_SEED)
    rest = [size << 9 | header_crc >> 2, ((header_crc & 3) << 6 | cycle) << 8 | trail]
    return [first, *rest, *(payload[k] << 8 | payload[k + 1] for k in range(0, len(payload), 2))]


def symbol(low, times=1, idle=False):
    """The word for a symbol: `low` bits of TxD low, a number that three divides, up to 189. A collision avoidance or media
    test symbol is the start sequence and 30 bits, once. A wakeup pattern has `idle` after every low part, three times as
    long: 15, 30 or 60 low bits at 2.5, 5 or 10 Mbit/s, 2 to 63 times."""
    if low % 3 or not 0 < low < 192 or not 0 < times < 64:
        raise ValueError("3 to 189 bits, 1 to 63 times")
    return times << 10 | idle << 6 | low // 3


def parts(speed=10e6, pins={"A": (8, 9, 8), "B": (10, 11, 9)}, start=None, wrong=False):
    """What to load: [(thread, program, names, {data address: words})]. `pins` has TxD, TxEN and RxD of the channels in
    use. `start` is the length of the start sequence in bits, 3 to 15 and three divides it.
    `wrong` gives the frame check sum the seed of the other channel."""
    slow = {10e6: 1, 5e6: 2, 2.5e6: 4}[speed]
    start = start or {1: 9, 2: 6, 4: 3}[slow]
    if start % 3 or not 3 <= start <= 15:
        raise ValueError("a start sequence of 3, 6, 9, 12 or 15 bits")
    # rows 0 and 1 are the byte start sequence, rows 2 to 9 the bits of a byte, row 10 takes bits and stays idle
    table = [(1, 1, 1, 1, 0), (0, 2, 0, 2, 0), *((0, k + 1, 1, k + 1, 1) for k in range(2, 9)), (0, 0, 1, 0, 1), (2, 10, 2, 10, 1)]
    table += [(2, 10, 2, 10, 1)] * 5
    letters = [("0", "0"), ("1", "0"), ("1", "1")]
    times = {"START": start // 3, "IDLE": {1: 7, 2: 11, 4: 19}[slow], "WATCH": 1000 * slow, "HOLD": {1: 11, 2: 24, 4: 49}[slow],
             "HALT": 4 * slow}  # fmt: skip
    residue = crc(0, 31, HEADER_POLY, 11, HEADER_SEED) << 21
    sums = voice(2, [("0", "x"), ("1", "x")], [(0, 0, 1, 0, 1)], track=False, msb=True, poly=HEADER_POLY << 21, residue=residue)
    loads, shared = [], None
    for name, (txd, txen, rxd) in sorted(pins.items()):
        k = "AB".index(name)
        names = {**NAMES, "V": VARS + 32 * k, "CH": k, "BUFFER": BUFFERS + 262 * k, "RX": rxd, **times}
        first = SEEDS["BA"[k] if wrong else name]
        words = voice(6, letters, table, rate=rate(10e6 * 6 / slow), most=2, msb=True, say=(txd, txen), hear=(rxd, NONE),
                      poly=FRAME_POLY << 8, mask=0xFFFF, mute=(2,))  # fmt: skip
        names["SEED"], source = seed(first) << 8, CHANNEL
        if shared is None:                      # the first program has the code of both, after that of its channel
            source += SHARED.replace("FRAME END", FAST_END if slow == 1 else SLOW_END)
            free = len(assemble(LOADER)[0])     # where the first program begins in an empty chip
            found = assemble(source, free, {**names, "BASE": 64 * k, "teach": 0})[1]
            shared = {label: found[label] for label in ("plan", "head", "body", "finish", "slot", "obey", "report")}
        else:
            names.update(shared)
        fresh = {VARS + 32 * k: [0] * 32}
        fresh[VARS + 32 * k][NAMES["BUF"]], fresh[VARS + 32 * k][NAMES["OTHER"]] = names["BUFFER"], names["BUFFER"] + 131
        loads += [(k, source, {**names, "BASE": 64 * k}, {64 * k: words, **fresh}), (2 + k, SUMS, {**names, "BASE": 128}, {128: sums})]
    return loads
