# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Protocols taught after the layout was finished. The chip did not change for any of them.

Each entry gives the source and the alphabet, like programs.py."""

from math import ceil

from alphabet import PLAIN, rate, voice
from programs import BEGIN, i2c_target as memories  # the memories listen as the I2C target does

PARITY = 1 << 31    # a check sum of one bit is a parity bit: start with 0 for even, 1 for odd

# ---- LED strip, WS2812 ------------------------------------------------------------------
# Three ticks for each bit: 100 is a zero and 110 is a one.
LED_STRIP = (
    BEGIN
    + """
        say 2           ; low: the strip waits for a new picture
        ldi r0 RESET&255
        ldih r0 RESET>>8
        timer set r0
        ldi r2 WORDS
        ldi r1 (BASE+64)&255
        ldih r1 (BASE+64)>>8
        wait timer
more:   ld r0 r1 +
        puth r0
        spell 16
        dbnz r2 more
        wait voice
        out r1
        halt
"""
)


def led_strip(pin, clock=60e6):
    letters = [("100", "x"), ("110", "x"), ("000", "x")]
    return voice(3, letters, PLAIN, rate=rate(2.4e6, clock), msb=True, track=False, say=(pin, 15))


# ---- Recorder -------------------------------------------------------------------------------
# One tick is one letter: 0 is a low wire and 1 is a high wire. A read of 32 bits is then 32 samples
# of the wire, and reads that are queued one behind the other lose none, as long as a tick lasts two
# clocks or more. With a tick on every clock the chip leaves out one tick between two reads. The loop
# takes six instructions, 24 clocks, for at least 64 clocks of samples. When the memory is full the
# host gets a word.
RECORDER = (
    BEGIN
    + """
        ldi r1 (BASE+64)&255
        ldih r1 (BASE+64)>>8
        ldi r2 WORDS&255
        ldih r2 WORDS>>8
        read 32
more:   read 32         ; the next 32 samples are asked for before these are stored
        getl r0
        geth r3 pop
        st r0 r1 +
        st r3 r1 +
        dbnz r2 more
        out r1
        halt
"""
)


def recorder(pin, clocks=2, clock=60e6):
    """One sample of a pin every `clocks` clocks. The first sample is bit 0 of the first word."""
    if clocks < 2:
        raise ValueError("a sample takes two clocks or more")
    ticks = rate(clock / clocks, clock)
    return voice(1, [("0", "x"), ("1", "x")], PLAIN, rate=ticks, most=0, track=False, hear=(pin, 15))


# ---- Eight memories on two wires -------------------------------------------------------------
# Eight I2C memories of 128 bytes, as eight 24C01 with their three address pins set to 0 to 7. Each
# has its own contents and its own pointer. A write gives the pointer and then bytes, which stay
# inside a page of 8. A read gives bytes from the pointer on, to the end of the memory and round.
# The bytes are in the data memory from BASE+128, two in a word, the first in the high half, and the
# pointers from BASE+64. A pointer counts bytes from the start of the data memory, so half of it is
# the address of the word. BASE is a multiple of 64, up to 128.
#
# The clock is never held: the byte after the one on the wire is found while that one is sent.
MEMORIES = (
    BEGIN
    + """
        ldi r1 BASE+64
        ldi r0 (2*BASE+256)&255
        ldih r0 (2*BASE+256)>>8
        ldi r3 128
        ldi r2 8
each:   st r0 r1 +          ; every memory points at its first byte
        add r0 r3
        dbnz r2 each
idle:   wait break          ; an edge of SDA while SCL is high
        pins r0
        ldi r1 1<<SDA
        and r0 r1
        br nonzero idle     ; SDA went high: that was a stop
        wait pin SCL 0
        ldih r3 0xff
        puth r3             ; eight ones: let the wire go and listen
        spell 8 x
        getl r0 pop
        br bad idle
        ldi r1 0xa0
        xor r1 r0
        shl r1 8
        shr r1 12
        br nonzero idle     ; the address does not begin with 1010: not for a memory
        say 0               ; acknowledge
        mov r2 r0
        shl r2 12
        shr r2 13           ; which of the eight
        ldi r1 BASE+64
        add r2 r1           ; r2 = where its pointer is
        shl r0 15
        br zero write
        ld r1 r2            ; a read
        call load
        spell 8 x
then:   call step
        st r1 r2            ; the pointer moves on when its byte goes out
        call load           ; the byte after this one, found before it is asked for
        getl r0 pop
        br bad idle
        say 1 x             ; let the wire go and hear the answer
        getl r0 pop
        bnl 0 idle          ; not acknowledged, or a stop instead of an answer: that was the last byte
        spell 8 x
        jmp then
write:  spell 8 x           ; the pointer comes first
        getl r0 pop
        br bad idle
        say 0
        spell 8 x           ; a byte, or a stop, or a new start
        shl r0 9
        shr r0 9
        ld r1 r2
        shr r1 7
        shl r1 7
        or r1 r0
        st r1 r2            ; the pointer is set, inside this memory
more:   getl r0 pop
        br bad idle
        say 0
        spell 8 x
        call store
        jmp more

load:   mov r0 r1           ; the byte at pointer r1 is the next to be sent
        shr r0 1
        ld r0 r0
        mov r3 r1
        shl r3 15
        br zero first
        swap r0 r0          ; the second byte of a word is its low half
first:  puth r0
        ret

step:   mov r0 r1           ; moves pointer r1 to the next byte: after the last comes the first
        addi r0 1
        shl r0 9
        shr r0 9
        shr r1 7
        shl r1 7
        or r1 r0
        ret

store:  shl r0 8            ; keeps the byte in r0 and moves the pointer on
        ld r3 r2
        mov r1 r3
        shr r1 1
        ld r1 r1            ; the word as it is
        shl r3 15
        br zero high
        shr r0 8
        shr r1 8
        shl r1 8
        br always join
high:   shl r1 8
        shr r1 8
join:   or r0 r1
        ld r3 r2
        mov r1 r3
        shr r1 1
        st r0 r1
        mov r1 r3
        addi r1 1
        shl r1 13
        shr r1 13
        shr r3 3
        shl r3 3
        or r3 r1            ; after the last byte of a page comes its first
        st r3 r2
        ret
"""
)

MEMORY, PAGE = 128, 8


def memory_words(contents):
    """The data words of some memories, given as bytes: 128 for each."""
    return [contents[i] << 8 | contents[i + 1] for i in range(0, len(contents), 2)]


def memory_bytes(words):
    return bytes(half for word in words for half in (word >> 8, word & 255))


# ---- 1-Wire ---------------------------------------------------------------------------------
# One slot is one letter. A read is a written one in which the device holds the wire low.
# Reads the nine bytes of a DS18B20 and gives them to the host, then 0 if their check sum is right.
ONE_WIRE = (
    BEGIN
    + """
        say 2 2 2       ; reset: eight slots low
        say 2 2 2
        say 2 2
        say 3           ; one slot later a device that is present pulls low
        wait voice
        pins r3
        say 3 3 3
        say 3 3 3
        say 3
        ldi r0 (1<<DQ)&255
        ldih r0 (1<<DQ)>>8
        and r0 r3
        br nonzero nobody
        ldi r0 0xcc     ; any device
        ldih r0 0xbe    ; read the scratchpad
        putl r0
        spell 16
        ldi r3 0        ; check sum
        ldi r2 9
more:   ldi r0 0xff
        putl r0
        spell 8 x
        geth r0 pop
        shr r0 8
        out r0
        xor r3 r0
        ldi r1 8
bit:    mov r0 r3
        shr r3 1
        shl r0 15
        br zero even
        ldi r0 0x8c
        xor r3 r0
even:   dbnz r1 bit
        dbnz r2 more
        out r3
        halt
nobody: ldi r0 0xff
        ldih r0 0xff
        out r0
        halt
"""
)


def one_wire(pin, clock=60e6):
    """16 ticks of 4.2 us. The wire is judged on the third one, 12.6 us after the slot starts."""
    letters = [("0" * 15 + "1", "x"), ("0" + "1" * 15, "x"), ("0", "x"), ("1", "x")]
    return voice(
        16, letters, PLAIN, rate=rate(1 / 4.2e-6, clock), most=0, track=False, drain=(True, False),
        say=(pin, 15), hear=(pin, 15), mask=1 << 13, mute=(2, 3),
    )  # fmt: skip


# ---- PS/2 ------------------------------------------------------------------------------------
# The keyboard owns the clock, so every letter is one falling edge long. First sends one byte to
# the keyboard, then passes on what it types. 0x100 is added to a byte with a wrong parity or stop.
PS2_HOST = (
    BEGIN
    + """
        pin CLK low     ; ask for the bus: 100 us
        ldi r0 (HOLD)&255
        ldih r0 (HOLD)>>8
        timer set r0
        wait timer
        say 0           ; start bit
        pin CLK release
        ldi r0 FIRST
        putl r0
        crc 1
        spell 8 crc
        spell 1 sendcrc
        say 1           ; stop bit, the wire is free for the answer
        wait voice
        pins r0
        ldi r1 (1<<DAT)&255
        ldih r1 (1<<DAT)>>8
        and r0 r1
        out r0          ; 0: the keyboard took the byte
        wait pin CLK 1
again:  crc 1
        hunt 1 0        ; start bit
        read 8 crc
        read 1 crc      ; parity
        getl r0 pop
        geth r0 pop
        read 1          ; stop bit
        getl r2 pop
        bnl 1 wrong
        br crcok right
wrong:  ldi r1 1
        jmp give
right:  ldi r1 0
give:   shl r0 1        ; the parity is above the byte
        shr r0 8
        shl r1 8
        or r0 r1
        wait pin CLK 1
        pin CLK low     ; no more keys until the host took this one
        out r0
full:   br out free
        jmp full
free:   pin CLK release
        jmp again
"""
)


def ps2(clk, dat):
    return voice(
        1, [("x", "0"), ("x", "1")], PLAIN, most=0, track=False, drain=(True, True), ticks="fall",
        tick_pin=clk, lag=0, say=(15, dat), hear=(15, dat), poly=PARITY,
    )  # fmt: skip


# ---- JTAG ------------------------------------------------------------------------------------
# The voice owns TCK, TDI and TDO. TMS is a pin of the thread, moved while TCK is low.
# Reads the identity of two devices, loads an instruction into both and then their registers.
JTAG = (
    BEGIN
    + """
        pin TMS high
        say 2
        wait voice
        ldi r3 0x5f     ; five ones reset every device, then the way to Shift-DR
        ldi r2 9
        call walk
        spell 32 x
        getl r0
        out r0
        geth r0 pop
        out r0
        call last32
        out r0
        out r1
        ldi r3 0x07     ; Update-DR, then the way to Shift-IR
        ldi r2 5
        call walk
        ldi r0 IR&255
        ldih r0 IR>>8
        call last16
        out r0
        ldi r3 0x03     ; Update-IR, then the way to Shift-DR
        ldi r2 4
        call walk
        ldi r0 DR&255
        ldih r0 DR>>8
        call last16
        out r0
        ldi r3 0x01     ; Update-DR and idle
        ldi r2 2
        call walk
        halt
walk:   ldi r0 1        ; r2 clocks with TMS from r3, the low bit first
        and r0 r3
        br zero low
        pin TMS high
        jmp go
low:    pin TMS low
go:     shr r3 1
        say 1
        wait voice
        dbnz r2 walk
        ret
last32: spell 31 x      ; the last bit of a shift goes with TMS high
        getl r0 pop
        wait voice
        pin TMS high
        spell 1 x
        getl r0
        geth r1 pop
        wait voice
        ret
last16: putl r0
        spell 15 x
        wait voice
        getl r1 pop
        shr r0 15
        putl r0
        pin TMS high
        spell 1 x
        geth r0 pop
        wait voice
        ret
"""
)


def jtag(tck, tdi, tdo, hertz, clock=60e6):
    """TDI changes while TCK is low and TDO is judged just before the rising edge."""
    letters = [("00011110", "0"), ("00011110", "1"), ("0", "1")]
    return voice(
        8, letters, PLAIN, rate=rate(8 * hertz, clock), most=0, track=False,
        say=(tck, tdi), hear=(15, tdo), mask=1 << 16 + 5, mute=(2,),
    )  # fmt: skip


# ---- SWD, the debug port of Arm ----------------------------------------------------------------
# The host sends a request byte, and two words of data if it is a write. It gets the answer of the
# device (1 is OK, 8 is added for a wrong parity) and two words of data if it was a read.
SWD = (
    BEGIN
    + """
        ldi r0 0xff
        ldih r0 0xff
        putl r0
        puth r0
        spell 32        ; line reset
        spell 24
        ldi r1 0x9e
        ldih r1 0xe7
        putl r1
        spell 16        ; from JTAG to SWD
        putl r0
        spell 32
        spell 24
idle:   ldi r0 0
        putl r0
        puth r0
        spell 8
        wait voice
        in r3
        ldi r0 4        ; bit 2 of the request: read
        and r0 r3
        br nonzero ask
        in r1
        in r2
ask:    putl r3
        spell 8
        ldi r0 0
        putl r0
        wait voice
        state 1         ; let go of the wire, then listen
        spell 4 x
        geth r0 pop
        shr r0 13
        wait voice
        addi r0 -1
        br nonzero wrong
        shl r3 13
        br negative load
        spell 1         ; write: the wire comes back after one clock
        wait voice
        state 0
        crczero
        putl r1
        puth r2
        spell 32 crc
        spell 1 sendcrc
        ldi r0 1
        out r0
        jmp idle
wrong:  addi r0 1
        out r0
        jmp turn
load:   spell 32 x
        getl r1
        geth r2 pop
        spell 1 x
        geth r3 pop
        shr r3 15
        mov r0 r1       ; fold 33 bits into one
        xor r0 r2
        xor r3 r0
        mov r0 r3
        shr r0 8
        xor r3 r0
        mov r0 r3
        shr r0 4
        xor r3 r0
        mov r0 r3
        shr r0 2
        xor r3 r0
        mov r0 r3
        shr r0 1
        xor r3 r0
        ldi r0 1
        and r3 r0
        shl r3 3
        or r3 r0
        out r3
        out r1
        out r2
turn:   wait voice
        spell 1
        wait voice
        state 0
        jmp idle
"""
)
# State 1 is the turnaround. The zero that is sent releases the wire for good (state 3), and the one
# that the pull-up gives starts plain listening (state 0). So both sides of the table part ways.
TURN = [(0, 0, 1, 0, 1), (2, 3, 1, 0, 1), (0, 0, 1, 0, 1), (2, 3, 2, 3, 1)]


def swd(clk, dio, hertz, clock=60e6):
    """The device reads and changes the wire on the rising edge, so it is judged just before one."""
    letters = [("00011110", "0"), ("00011110", "1"), ("00011110", "x")]
    return voice(
        8, letters, TURN, rate=rate(8 * hertz, clock), most=0, track=False,
        say=(clk, dio), hear=(15, dio), mask=1 << 16 + 5, mute=(2,), poly=PARITY,
    )  # fmt: skip


def swd_request(address, read, port=0):
    """The request byte of a register: `port` 0 is the debug port, 1 the access port."""
    a2, a3 = address >> 2 & 1, address >> 3 & 1
    return 0x81 | port << 1 | read << 2 | a2 << 3 | a3 << 4 | (port ^ read ^ a2 ^ a3) << 5


# ---- CAN 2.0 -------------------------------------------------------------------------------------
# Two threads. The ear follows the bus, checks every frame and decides. The mouth sends what the ear
# asks for: a frame, an acknowledge or an error flag. The ear paces it, so the mouth stops at once
# when another node wins the arbitration or when anybody reports an error.
#
# Memory at CELLS: what the mouth has to do (1 error flag, 2 frame), a frame that waits, errors in a row.
# At CELLS+8 the frame to send: can_frame() makes it. At CELLS+24 the last frame heard: the first 13 bits
# after the start, the last 32 bits before the data (two words), and the data, one byte in each word.
# The host writes any word to the ear to send. The ear answers 1 sent, 2 heard, 3 after 32 errors in a row.
CAN_EAR = (
    BEGIN
    + """
quiet:  abort
        wait pin RX 1   ; the bus is idle after 11 recessive bits
        ldi r0 IDLE
        timer set r0
        wait pin RX 0 timer
        pins r0
        ldi r2 (1<<RX)&255
        ldih r2 (1<<RX)>>8
        and r0 r2
        br zero quiet
        call listen
        ldi r2 CELLS&255
        ldih r2 CELLS>>8
look:   ld r0 r2 1      ; a frame that still has to go?
        mov r0 r0
        br nonzero ask
poll:   br in take
        br busy poll
other:  read 13 crc     ; somebody else started
        ldi r1 0
        jmp header
take:   in r0
        ldi r0 1
        st r0 r2 1
ask:    call order
armed:  br busy still   ; the mouth prepares, and the bus may stop being idle
        signal STOP
        signal GO
        jmp other
still:  ld r0 r2
        mov r0 r0
        br nonzero armed
        signal GO
ours:   ldi r1 1        ; the frame is ours until somebody wins
        ld r3 r2 8      ; our identifier, its first bit at bit 14
        ldi r2 12
        read 1 crc
arb:    read 1 crc      ; one read always waits behind the active one
        shl r3 1        ; negative: we sent a recessive bit
        getl r0 pop
        br bad wrong
        br negative one
        bl 0 same
        jmp lost
wrong:  jmp error       ; too far for a branch
one:    bl 1 same
lost:   signal STOP     ; somebody sent a dominant bit: go on as a listener
        signal GO
        ldi r1 0
        jmp rest
left:   read 1 crc
        getl r0 pop
        br bad wrong
rest:   dbnz r2 left
        jmp header
same:   dbnz r2 arb
        signal GO       ; the bus is ours
header: read 5 crc
        getl r0 pop
        br bad error
        ldi r3 (CELLS+24)&255
        ldih r3 (CELLS+24)>>8
        st r0 r3 +
        bnl 1 plain
        read 20 crc     ; a long identifier
        getl r0 pop
        br bad error
plain:  read 8 crc      ; data, or the first half of the check sum
        getl r0
        br bad error
        geth r2 pop
        st r2 r3 +
        st r0 r3 +
        ldi r2 15       ; number of bytes
        and r2 r0
        shl r0 9
        br negative asks
        jmp full
asks:   ldi r2 0        ; a remote frame has none
full:   ldi r0 8
        cmp r2 r0
        br negative few
        mov r2 r0
few:    mov r1 r1
        br zero data
        signal GO
data:   mov r2 r2
        br zero tail
more:   read 8 crc
        getl r0 pop
        br bad error
        st r0 r3 +
        mov r1 r1
        br zero next
        signal GO
next:   dbnz r2 more
tail:   read 7 crc
        getl r0 pop
        br bad error
        read 1          ; the delimiter, after a stuffed bit if there is one
        getl r0 pop
        br bad error
        read 1 raw      ; the acknowledge slot
        br crcbad late
        mov r1 r1
        br nonzero mine
        getl r0 pop
        signal GO       ; acknowledge at once: at 1 Mb/s every instruction is a fifteenth of a bit
        br bad error    ; a broken delimiter: the error flag takes over from the acknowledge
        bnl 1 error
        read 1 raw
        getl r0 pop
        br bad error
        jmp end
mine:   getl r0 pop
        br bad error
        bnl 1 error
        read 1 raw
        getl r0 pop
        br bad error
        bnl 0 error     ; nobody heard us
end:    state 15        ; end of frame: seven recessive bits, anything else is illegal
        read 7
        getl r0 pop     ; the delimiter of the acknowledge, which may still hold a late one
        br bad error
        ldi r3 0        ; 1 when the mouth has the next frame ready
        mov r1 r1
        br nonzero eof
        ldi r2 CELLS&255
        ldih r2 CELLS>>8
        ld r0 r2 1
        mov r0 r0
        br nonzero soon
        br in fresh
        jmp eof
fresh:  in r0
        ldi r0 1
        st r0 r2 1
soon:   call order
        ldi r3 1
eof:    getl r0 pop
        br bad error
        call listen
        mov r3 r3
        br zero calm
        signal GO
calm:   ldi r2 CELLS&255
        ldih r2 CELLS>>8
        ldi r0 0
        st r0 r2 2
        mov r1 r1
        br zero tell
        st r0 r2 1      ; sent: nothing waits any more
tell:   ldi r0 2
        sub r0 r1
        br out give     ; without this the host did not take the last answer
        jmp told
give:   out r0
told:   mov r3 r3
        br nonzero ours
        jmp look
listen: state 1         ; after a start bit: one dominant bit so far
        crczero
        hunt 1 1
        ret
order:  ldi r0 2
        st r0 r2
        signal STOP
        signal GO
        ret
late:   getl r0 pop     ; a wrong check sum is reported after the acknowledge
        br bad error
        getl r0 pop
error:  ldi r2 CELLS&255
        ldih r2 CELLS>>8
        ldi r0 1
        st r0 r2
        signal STOP
        signal GO
        ld r0 r2 2
        addi r0 1
        st r0 r2 2
        shr r0 5
        br nonzero off
        jmp quiet
off:    ldi r0 3
        out r0
        halt
"""
)
CAN_MOUTH = (
    BEGIN
    + """
begin:  ldi r3 CELLS&255
        ldih r3 CELLS>>8
idle:   wait flag GO
        br flag STOP stop
        say 2           ; acknowledge
        jmp idle
stop:   wait flag STOP
        abort           ; the wire is recessive at once
        ld r0 r3
        addi r0 -1
        br zero flag
        addi r0 -1
        br nonzero idle
        crczero
        state 9         ; after a recessive bit
        mov r1 r3
        addi r1 8
        ld r0 r1 +
        puth r0
        ld r0 r1 +
        putl r0
        ld r2 r1 +
        ldi r0 0
        st r0 r3        ; ready
        wait flag GO
        br flag STOP stop
        ldi r0 SPACE
        timer set r0    ; three bits after the frame before
        pins r3
        ldi r0 (1<<RX)&255
        ldih r0 (1<<RX)>>8
        and r0 r3
        br zero begin   ; too late, another frame has started
        wait pin RX 0 timer     ; or together with another node
        spell 19 crc    ; start, identifier, remote, two zeros, length
        ldi r3 CELLS&255
        ldih r3 CELLS>>8
        wait flag GO    ; the arbitration is won
        br flag STOP stop
        mov r2 r2
        br zero check
more:   ld r0 r1 +
        puth r0
        spell 8 crc
        wait flag GO
        br flag STOP stop
        dbnz r2 more
check:  spell 15 sendcrc
        wait flag GO
        br flag STOP stop
        say 1
        jmp idle
flag:   say 0 0 0
        say 0 0 0
        say 1
        jmp idle
"""
)


def can_table():
    """A bit of the other level after five equal ones. State = 8 x level + equal bits so far."""
    table = [(0, 0, 0, 0, 0)] * 16
    for level in (0, 1):
        for run in range(1, 6):
            flip = (1 - level, 8 * (1 - level) + 1)
            stay = (level, 8 * level + run + 1)
            zero, one = (stay, flip) if level == 0 else (flip, stay)
            table[8 * level + run] = (*zero, *one, 1) if run < 5 else (*flip, *flip, 0)
    table[15] = (1, 15, 1, 15, 1)       # only recessive bits: the end of a frame
    return table


def can(bits_per_second, tx=15, rx=15, clock=60e6):
    """16 ticks for one bit. The ear locks 12 ticks after the start bit falls, and moves by a tick when
    an edge enters a letter, so it decides between 75 % and 100 % of a bit. Dominant levels last longer
    when two nodes send them one after the other, so a recessive bit is judged by its last 8 ticks."""
    letters = [("xxxx" + "0" * 12, "x"), ("x" * 8 + "1" * 8, "x")]
    if tx != 15:
        letters = [("0", "x"), ("1", "x"), ("0" * 15 + "1", "x")]
    return voice(
        16, letters, can_table(), rate=rate(16 * bits_per_second, clock), most=5, msb=True,
        say=(tx, 15), hear=(rx, 15), poly=0x4599 << 17,
    )  # fmt: skip


def can_names(bits_per_second, cells, rx, go, stop, clock=60e6):
    """The names that both programs need. `go` and `stop` are two of the four signals."""
    bit = clock / bits_per_second / 16
    return {
        "CELLS": cells, "RX": rx, "GO": go, "STOP": stop,
        "IDLE": round(10.6 * bit), "SPACE": ceil(3 * bit - 1.5) + 1,
    }  # fmt: skip


def can_frame(identifier, data=b"", remote=0):
    """The words of a frame to send, for CELLS+8. A remote frame asks for `remote` bytes."""
    length = remote or len(data)
    head = identifier << 20 | bool(remote) << 19 | length << 13
    return [head >> 16, head & 0xFFFF, len(data), *(byte << 8 for byte in data)]


def can_heard(words):
    """(identifier, long, remote, length, data) from the words at CELLS+24."""
    first, high, low = words[:3]
    tail, long = high << 16 | low, first & 1
    identifier = first >> 2 & 0x7FF
    if long:
        identifier = identifier << 18 | tail >> 7 & 0x3FFFF
    length, remote = tail & 15, bool(tail & 64)
    count = 0 if remote else min(length, 8)
    return identifier, bool(long), remote, length, bytes(w & 255 for w in words[3 : 3 + count])
