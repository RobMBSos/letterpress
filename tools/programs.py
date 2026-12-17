# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Example programs. Each entry gives the source and the alphabet of one protocol role."""

from alphabet import PLAIN, rate, usb_table, voice

# Shared by all threads: copies 59 words from data memory at r1 into the voice.
LOADER = """
teach:  ldi r2 0
        ldi r3 59
next:   ld r0 r1 +
        cfg r0 [r2]
        addi r2 1
        dbnz r3 next
        ret
"""
BEGIN = """
        ldi r1 BASE&255
        ldih r1 BASE>>8
        call teach
"""

# ---- UART -----------------------------------------------------------------------------
UART_TX = (
    BEGIN
    + """
send:   in r0
        putl r0
        say 0           ; start bit
        spell 8
        say 1           ; stop bit
        jmp send
"""
)
UART_RX = (
    BEGIN
    + """
again:  hunt 1 1        ; a start bit with at most one wrong tick
        read 8
        read 1 raw      ; the stop bit, as a letter
        geth r0 pop
        geth r1 pop
        bnl 1 again     ; not a stop bit: framing error or break
        shr r0 8
        out r0
        jmp again
"""
)


def uart(baud, tx=15, rx=15, clock=60e6):
    return voice(8, [("0", "x"), ("1", "x")], PLAIN, rate=rate(8 * baud, clock), most=3, say=(tx, 15), hear=(rx, 15))


# ---- 10BASE-T ---------------------------------------------------------------------------
ETH_TX = (
    BEGIN
    + """
        crc 32
        ldi r1 (BASE+64)&255
        ldih r1 (BASE+64)>>8
        ldi r2 WORDS32
        ldi r0 0x55
        ldih r0 0x55
        putl r0
        puth r0
        spell 32
        putl r0
        ldih r0 0xd5    ; start of frame delimiter
        puth r0
        spell 32
more:   ld r0 r1 +
        putl r0
        ld r0 r1 +
        puth r0
        spell 32 crc
        dbnz r2 more
        spell 32 sendcrc
        say 2 2 2       ; start of idle, 300 ns high
        say 3
        wait voice
        out r1
        halt
"""
)
# Any number of bytes. Reports the length with the check sequence, or 0 if the frame is bad.
ETH_RX = (
    BEGIN
    + """
        crc 32
        ldi r1 (BASE+64)&255
        ldih r1 (BASE+64)>>8
        state 0
        hunt 3 1        ; lock on either bit
        sync 1 1        ; end of the delimiter
        read 32 crc
        getl r0 pop
        ldi r2 0        ; bits so far
more:   read 32 crc     ; one read is always queued ahead
        getl r0
        br bad done
        st r0 r1 +
        geth r0 pop
        st r0 r1 +
        addi r2 4
        jmp more
done:   stat r3         ; the bits of the last read are at the top of the result
        shr r3 6
        ldi r0 0x18
        and r3 r0       ; 0, 8, 16 or 24
        br zero ends
        shr r3 3
        add r2 r3
        dbnz r3 more1
        geth r0         ; one byte
last:   shr r0 8
        st r0 r1
        jmp ends
more1:  dbnz r3 three
        geth r0         ; two bytes
        st r0 r1
        jmp ends
three:  getl r3         ; bits 8 to 31
        shr r3 8
        geth r0
        shl r0 8
        or r3 r0
        st r3 r1 +
        geth r0
        jmp last
ends:   br crcok good
        ldi r2 0        ; a bad frame has no length
good:   out r2
        halt
"""
)


def ethernet(tx=(15, 15), rx=(15, 15)):
    letters = [("111000", "000111"), ("000111", "111000"), ("1", "0"), ("x", "x")]
    # Only the four ticks around the middle of a bit are compared. There a steady line differs
    # from both bits by four ticks, so the end of the frame is an illegal letter.
    return voice(
        6, letters, PLAIN, most=3, say=tx, hear=rx, poly=0x04C11DB7, residue=0xC704DD7B,
        crc_inv=True, mute=(2, 3), mask=0x001E001E, calm=12,
    )  # fmt: skip


# ---- USB low speed ------------------------------------------------------------------------
USB_SYNC = """
        say 0 1 0
        say 1 0 1
        say 0 0
        state 1
"""
USB_HOST = (
    BEGIN
    + """
        say 1           ; drive J
"""
    + USB_SYNC
    + """
        ldi r0 0x69     ; IN token
        putl r0
        spell 8
        ldi r0 TOKEN&255
        ldih r0 TOKEN>>8
        putl r0
        spell 16
        say 2 2 1       ; end of packet
        say 3
        wait voice
        ldi r0 0x77     ; 100 us: by then the longest answer has ended
        ldih r0 1
        timer set r0 watch
        ldi r1 (BASE+64)&255
        ldih r1 (BASE+64)>>8
        state 1
        crc 16
        hunt 1 2
        sync 0 0
        read 8
        geth r0 pop
        read 16 crc
        geth r2 pop     ; the name of the packet, at the top
more:   read 16 crc
        geth r0 pop
        br bad done
        st r0 r1 +
        jmp more
done:   timer set r0
        br crcbad bad
        shr r2 8
        ldi r0 0x4b     ; DATA1
        cmp r0 r2
        br zero good
bad:    ldi r3 0xee     ; damaged or nothing at all: no acknowledge, so the device sends it again
        out r3
        halt
good:   out r1
        ldi r0 0xd2     ; ACK
        say 3 3 3
"""
    + USB_SYNC
    + """
        putl r0
        spell 8
        say 2 2 1
        say 3
        wait voice
        halt
"""
)
# Answers only the token TOKEN: its own address and endpoint with their check sum.
USB_DEVICE = (
    BEGIN
    + """
idle:   abort
        state 1
        hunt 1 2
        sync 0 0
        read 8
        geth r0 pop
        br bad idle
        read 16
        geth r0 pop     ; the name of the packet, at the top
        br bad idle
        read 8          ; must stop on the end of packet
        geth r1 pop
        br bad idle
        geth r2 pop
        bnl 2 idle
        ldi r2 (BASE+80)&255
        ldih r2 (BASE+80)>>8
        st r0 r2 +      ; kept for the host, the answer cannot wait for it
        st r1 r2
        shr r0 8
        ldi r3 0x69     ; IN token
        cmp r0 r3
        br nonzero idle
        ldi r3 TOKEN&255
        ldih r3 TOKEN>>8
        cmp r1 r3
        br nonzero idle
        say 3 3 3       ; turnaround
"""
    + USB_SYNC
    + """
        crc 16
        ldi r0 0x4b     ; DATA1
        putl r0
        spell 8
        ldi r1 (BASE+64)&255
        ldih r1 (BASE+64)>>8
        ldi r2 4
more:   ld r0 r1 +
        putl r0
        spell 16 crc
        dbnz r2 more
        spell 16 sendcrc
        say 2 2 1
        say 3
        wait voice
        ldi r0 225      ; 60 us
        timer set r0 watch
        state 1
        hunt 1 2
        sync 0 0
        read 8
        geth r0 pop
        geth r0 pop
        timer set r0
        br bad idle     ; no acknowledge: the host will ask again
        swap r1 r0
        ldi r2 0xff
        and r1 r2
        ldi r2 0xd2     ; ACK
        cmp r1 r2
        br nonzero idle
        out r0
        halt
"""
)


def usb_low_speed(plus, minus):
    letters = [("1", "0"), ("0", "1"), ("0", "0"), ("x", "x")]  # K, J, SE0, release
    # both wires low is a letter of its own, so the nearest letter tells a shaken bit from the end
    return voice(
        10, letters, usb_table(), rate=rate(15e6), most=8, say=(plus, minus), hear=(plus, minus),
        poly=0x80050000, residue=0x800D0000, crc_inv=True, mute=(3,),
    )  # fmt: skip


# ---- I2C ------------------------------------------------------------------------------------
I2C_CONTROLLER = (
    BEGIN
    + """
        say 2           ; START
        ldi r0 0
        ldih r0 0xa1    ; address 0x50, read
        puth r0
        spell 8
        say 1 x         ; release SDA and hear the answer
        getl r0 pop
        bnl 0 stop
        ldi r0 0xff
        ldih r0 0xff
        puth r0
        spell 8 x
        say 0           ; ACK
        getl r0 pop
        out r0
        ldi r0 0xff
        ldih r0 0xff
        puth r0
        spell 8 x
        say 1           ; NACK
        getl r0 pop
        out r0
stop:   say 3
        wait voice
        pins r0
        out r0
        halt
"""
)
I2C_TARGET = (
    BEGIN
    + """
        ldi r3 0xff
        ldih r3 0xff
idle:   wait break      ; an edge of SDA while SCL is high
        pins r0
        ldi r1 1<<SDA
        and r0 r1
        br nonzero idle ; SDA went high: that was a STOP
        wait pin SCL 0
        puth r3
        spell 8 x
        getl r0 pop
        br bad idle
        ldi r1 0xff
        and r0 r1
        ldi r1 0xa1
        cmp r0 r1
        br nonzero idle
        pin SCL low     ; stretch the clock while we think
        say 0           ; ACK
        ldi r2 250
think:  dbnz r2 think
        ldi r0 0
        ldih r0 FIRST
        puth r0
        pin SCL release
        spell 8 x
        getl r0 pop
        say 1 x
        getl r0 pop
        bnl 0 idle
        ldi r0 0
        ldih r0 SECOND
        puth r0
        spell 8 x
        getl r0 pop
        say 1 x
        getl r0 pop
        jmp idle
"""
)


def i2c_controller(scl, sda, speed=400e3):
    letters = [
        ("0000w110", "00000000"), ("0000w110", "11111111"),   # zero, one
        ("11111110", "11110000"), ("0000w111", "00000011"), ("0000w111", "11111111"),
    ]  # START, STOP, repeated START setup  # fmt: skip
    return voice(
        8, letters, PLAIN, rate=rate(8 * speed), most=15, track=False, drain=(True, True), msb=True,
        say=(scl, sda), hear=(scl, sda), mask=0x00060000, mute=(2, 3, 4),
    )  # fmt: skip


def i2c_target(scl, sda):
    return voice(
        2, [("xx", "00"), ("xx", "11")], PLAIN, most=0, track=False, drain=(True, True), msb=True,
        ticks="both", tick_pin=scl, lag=0, brk=("edge", sda), say=(15, sda), hear=(scl, sda), mask=0x00020000,
    )  # fmt: skip


# ---- SPI ---------------------------------------------------------------------------------------
# Controller: 4 bytes out, 4 bytes back, from the mailbox to the mailbox.
SPI_CONTROLLER = (
    BEGIN
    + """
        pin CS high
        say 2           ; the clock at its idle level
        wait voice
again:  in r0
        puth r0
        in r0
        putl r0
        pin CS low
        spell 32 x
        geth r0
        getl r1 pop
        wait voice
        pin CS high
        out r0
        out r1
        jmp again
"""
)
# Target: hears a command byte, answers with three bytes from data memory.
SPI_TARGET = (
    BEGIN
    + """
        ldi r3 0xff
        ldih r3 0xff
again:  wait pin CS 0
LEAD        puth r3
        spell 8 x       ; release MISO and hear the command
        ldi r1 (BASE+64)&255
        ldih r1 (BASE+64)>>8
        ld r2 r1 +
        puth r2         ; the answer is ready before the command ends
        ld r2 r1
        putl r2
        spell 24        ; queued: it starts by itself after the last command bit
        getl r0 pop
        out r0
        wait break      ; select goes high
        jmp again
"""
)


def spi_target_program(mode):
    # Modes 1 and 3 change data on the first edge, so the letters start after it.
    lead = f"        wait pin SCK {1 - (mode >> 1)}\n" if mode & 1 else ""
    return SPI_TARGET.replace("LEAD", lead)


def spi_controller(mode, sck, mosi, miso, hertz, clock=60e6):
    """Eight ticks for one bit. MISO is judged on the tick of the sampling edge and the next one."""
    clocks = ("00011110", "11110000", "11100001", "00001111")
    sample = (3, 4, 3, 4)[mode]
    mask = sum(1 << 16 + 7 - k for k in range(sample, min(sample + 2, 8)))
    # wire B says MOSI and hears MISO, so a letter is compared with the other device's bit
    letters = [(clocks[mode], "0"), (clocks[mode], "1"), (str(mode >> 1), "1")]
    return voice(
        8, letters, PLAIN, rate=rate(8 * hertz, clock), most=15, track=False, msb=True,
        say=(sck, mosi), hear=(15, miso), mask=mask, mute=(2,),
    )  # fmt: skip


def spi_target(mode, sck, mosi, miso, cs):
    """Two ticks for one bit, one for each clock edge. Select going high is the break."""
    return voice(
        2, [("xx", "00"), ("xx", "11")], PLAIN, most=0, track=False, msb=True, ticks="both",
        tick_pin=sck, lag=0, brk=("rise", cs), say=(15, miso), hear=(15, mosi),
        mask=1 << 17,   # the bit is stable since the edge before
    )  # fmt: skip
