# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""USB 2.0 at low speed: a device with a control endpoint and one interrupt endpoint, and a host for one such device that is
connected directly. Two threads and one voice each. usb_host.md tells how a processor uses them.

A bit is one letter of ten ticks: K, J, both wires low, or let go. The table of the voice makes NRZI and the stuffed zeros.

The device answers every packet by itself in time. The processor only prepares what is behind it: it sees a SETUP some time later and
writes the reply. Until then the chip says NAK. A reply names the SETUP that it is for, so a late one can not answer the wrong one.

The host works through whole control transfers and polls, with toggles, repeats and the frame of 1 ms. Packets begin only when there is
time for them before the next frame.
"""

from alphabet import rate, usb_table, voice
from programs import BEGIN

OK, NAK, STALL, ERROR, LONG = range(5)
PIDS = {"OUT": 0xE1, "IN": 0x69, "SETUP": 0x2D, "DATA0": 0xC3, "DATA1": 0x4B, "ACK": 0xD2, "NAK": 0x5A, "STALL": 0x1E}
RESET, POLL, CONTROL = 0x8000, 0x4000, 0

# Both roles. r3 is always the place of the block. send: the packet r0, with r2 bytes from r1 and their check sum. r2 = 0x8000: nothing
# after the name. r2 = 0xffff: the 16 bits of r1. hark: wait r0 for a packet, then hear it to r1: the name is in r0, r2 is 11 - bytes.
PACKETS = """
send:   wait pin DM 1   ; the end of the packet before
        say 3 3
        say 0 1 0
        say 1 0 1
        say 0 0
        state 1
        crc 16
        putl r0
        spell 8
        mov r2 r2
        br negative short
        br zero sum
body:   ld r0 r1 +
        putl r0
        spell 8 crc
        dbnz r2 body
sum:    spell 16 sendcrc
        jmp last
short:  shl r2 1
        br zero last
        putl r1
        spell 16
last:   say 2 2 1
        say 3
        wait voice
        ret

hark:   timer set r0
        wait pin DM 0 timer
        pins r0
        shl r0 15-DM
        br negative none
        ldi r0 LONGEST&255
        ldih r0 LONGEST>>8
        timer set r0 watch      ; so that a wire that stands still ends it
hear:   crc 16
        state 1
        hunt 1 2
        sync 0 0
        read 8
        getl r0 pop
        br bad fail
        read 8 crc
        geth r0 pop
        br bad fail
        shr r0 8
        st r0 r3 NAME
        ldi r2 11
more:   read 8 crc
        geth r0 pop
        br bad over
        shr r0 8
        st r0 r1 +
        dbnz r2 more
        jmp fail
over:   bnl 2 fail      ; only both wires low end a packet
        stat r0
        shl r0 4
        shr r0 10
        br nonzero fail ; and not inside a byte
        timer set r0    ; let go of the watch
        ld r0 r3 NAME
        ret
"""

DEVICE = (
    BEGIN
    + """
        ldi r3 BLOCK&255
        ldih r3 BLOCK>>8
        jmp idle
"""
    + PACKETS
    + """
fail:   ldi r1 12       ; not a packet. Go on after its end: both wires low, or eight bits of J
still:  pins r0
        shl r0 15-DP
        br negative fail
        pins r0
        shl r0 15-DM
        br negative quiet
        pins r0
        shl r0 15-DP
        br negative fail
        jmp idle
quiet:  dbnz r1 still

none:
idle:   abort
        timer set r0
        ldi r1 (BLOCK+HEARD)&255
        ldih r1 (BLOCK+HEARD)>>8
        call hear
        addi r2 -9
        br nonzero idle         ; no token
        ld r2 r3 HEARD
        ld r1 r3 HEARD+1
        shl r1 8
        or r1 r2
        ld r2 r3 TOKEN0
        cmp r1 r2
        br zero zero
        ld r2 r3 TOKEN1
        cmp r1 r2
        br nonzero idle
        ldi r2 0x69
        cmp r0 r2
        br nonzero idle
        ld r2 r3 READY          ; endpoint 1
        mov r2 r2
        br zero nak
        br negative stall
        ldi r1 15
        and r2 r1
        ldi r1 (BLOCK+REPORT)&255
        ldih r1 (BLOCK+REPORT)>>8
        ld r0 r3 TOGGLE1
        call send
        ldi r0 AFTER
        ldi r1 (BLOCK+HEARD)&255
        ldih r1 (BLOCK+HEARD)>>8
        call hark
        addi r2 -11
        br nonzero idle
        ldi r2 0xd2
        cmp r0 r2
        br nonzero idle         ; no acknowledge: the same again next time
        ldi r2 0
        st r2 r3 READY
        ld r0 r3 TOGGLE1
        ldi r2 0x88
        xor r0 r2
        st r0 r3 TOGGLE1
        jmp tell

nak:    ldi r0 0x5a
        jmp say
stall:  ldi r0 0x1e
say:    ldi r2 0
        ldih r2 0x80
        call send
        jmp idle

zero:   ldi r2 0x69
        cmp r0 r2
        br zero give
        ldi r2 0x2d
        cmp r0 r2
        br zero setup
        ldi r2 0xe1
        cmp r0 r2
        br nonzero back
        wait pin DM 1
        ld r0 r3 COUNT
        ldi r1 (BLOCK+TAKEN)&255
        ldih r1 (BLOCK+TAKEN)>>8
        add r1 r0
        ldi r0 WAIT
        call hark
        br crcbad back
        ld r1 r3 REPLY          ; a request that the processor refused
        ld r0 r3 SETUPS
        xor r0 r1
        shr r0 8
        br nonzero take
        shl r1 15
        br negative stall
take:   ld r0 r3 NAME
        ld r1 r3 TOGGLE_OUT
        cmp r0 r1
        br nonzero twice
        ldi r0 0x88
        xor r1 r0
        ldi r0 9
        sub r0 r2
        ld r2 r3 COUNT
        add r2 r0
        ldi r0 ROOM
        cmp r0 r2
        br negative stall
        st r2 r3 COUNT
        st r1 r3 TOGGLE_OUT
        br out news
ack:    ldi r0 0xd2
        jmp say
news:   out r3
        jmp ack
twice:  ldi r2 0x88             ; the acknowledge before was lost
        xor r0 r2
        cmp r0 r1
        br zero ack
        jmp idle

back:   jmp idle

setup:  wait pin DM 1
        ld r2 r3 SETUPS         ; not over the one that the processor may be reading
        not r2 r2
        shl r2 7
        shr r2 15
        shl r2 4
        ldi r1 (BLOCK+REQUEST)&255
        ldih r1 (BLOCK+REQUEST)>>8
        add r1 r2
        ldi r0 WAIT
        call hark
        br crcbad back
        addi r2 -1
        br nonzero back
        ldi r1 0xc3
        cmp r0 r1
        br nonzero back
        st r2 r3 COUNT          ; r2 is 0
        ldi r0 0x4b
        st r0 r3 TOGGLE_IN
        st r0 r3 TOGGLE_OUT
        ldi r1 0
        ldih r1 1
        ld r0 r3 SETUPS
        add r0 r1
        st r0 r3 SETUPS
        br out news
        jmp ack

give:   ld r1 r3 REPLY
        ld r0 r3 SETUPS
        xor r0 r1
        shr r0 8
        br nonzero nak
        shl r1 15
        br negative stall
        ld r2 r3 LEFT
        ldi r1 8
        cmp r2 r1
        br negative some
        mov r2 r1
some:   st r2 r3 SIZE
        ld r1 r3 FROM
        ld r0 r3 TOGGLE_IN
        call send
        ldi r0 AFTER
        ldi r1 (BLOCK+HEARD)&255
        ldih r1 (BLOCK+HEARD)>>8
        call hark
        addi r2 -11
        br nonzero back
        ldi r2 0xd2
        cmp r0 r2
        br nonzero back
        ld r0 r3 TOGGLE_IN
        ldi r2 0x88
        xor r0 r2
        st r0 r3 TOGGLE_IN
        ld r2 r3 SIZE
        ld r0 r3 FROM
        add r0 r2
        st r0 r3 FROM
        ld r0 r3 LEFT
        sub r0 r2
        st r0 r3 LEFT
        ld r1 r3 REPLY
        shl r1 14
        br negative apply
tell:   br out note
        jmp idle
note:   out r3
        jmp idle
apply:  ld r0 r3 NEXT0          ; the new address counts from here
        st r0 r3 TOKEN0
        ld r0 r3 NEXT1
        st r0 r3 TOKEN1
        ldi r0 0xc3
        st r0 r3 TOGGLE1
        jmp tell
"""
)

# Both wires low for 100 us: a reset.
WATCH = """
        ldi r3 BLOCK&255
        ldih r3 BLOCK>>8
        ldi r1 1<<DP|1<<DM
high:   ldi r2 PATIENT&255
        ldih r2 PATIENT>>8
low:    pins r0
        and r0 r1
        br nonzero high
        dbnz r2 low
        st r2 r3 TOKEN1         ; r2 is 0, and no token is 0
        st r2 r3 READY
        ldi r0 HOME&255
        ldih r0 HOME>>8
        st r0 r3 TOKEN0
        ldi r2 0
        ldih r2 1
        ld r0 r3 SETUPS         ; no reply from before counts any more
        add r0 r2
        st r0 r3 SETUPS
        ldi r0 0xff
        st r0 r3 REQUEST        ; and no request either
        st r0 r3 REQUEST+16
        ld r0 r3 RESETS
        addi r0 1
        st r0 r3 RESETS
        br out tell
held:   pins r0
        and r0 r1
        br zero held
        jmp high
tell:   out r0
        jmp held
"""

HOST = (
    BEGIN
    + """
        ldi r3 BLOCK&255
        ldih r3 BLOCK>>8
        ldi r0 0
        st r0 r3 LIVE
        jmp idle
"""
    + PACKETS
    + """
none:
fail:   jmp fault
slot:   br flag1 edge   ; not enough time in this frame
        ret
edge:   ld r0 r3 LIVE
        mov r0 r0
        br zero dead
        wait flag 0
        wait flag 1
        say 2 2 1       ; keep-alive
        say 3
        wait voice
        ret
dead:   wait flag 0
        wait flag 1
        ret

tick:   call edge
idle:   br flag1 tick
        br in order
        jmp idle
order:  in r1
        mov r1 r1
        br negative begin
        ldi r0 0
        st r0 r3 DONE
        ldi r0 1
        ld r2 r3 TOKEN
        shl r1 1
        br negative poll
        st r2 r3 WHOM
        ldi r2 0xc3             ; the SETUP
        st r2 r3 TOGGLE
        ldi r2 (BLOCK+SETUP)&255
        ldih r2 (BLOCK+SETUP)>>8
        st r2 r3 WHERE
        ldi r2 8
        st r2 r3 SIZE
        jmp stage
begin:  jmp reset
poll:   ld r2 r3 TOKEN1
        st r2 r3 WHOM
        ld r2 r3 TOGGLE1
        st r2 r3 TOGGLE
        ldi r2 (BLOCK+DATA)&255
        ldih r2 (BLOCK+DATA)>>8
        st r2 r3 WHERE
        ldi r0 6

stage:  st r0 r3 STAGE          ; 1 SETUP, 2 data in, 3 data out, 4 status in, 5 status out, 6 poll
        ld r0 r3 PATIENCE
        st r0 r3 WAITS
        ldi r0 3
        st r0 r3 TRIES
again:  call slot
        ld r1 r3 WHOM
        ld r2 r3 STAGE
        ldi r0 1
        and r0 r2
        br zero ask
        ldi r0 0xe1
        dbnz r2 put
        ldi r0 0x2d
put:    ldi r2 0xff
        ldih r2 0xff
        call send
        ld r0 r3 TOGGLE
        ld r1 r3 WHERE
        ld r2 r3 SIZE
        call send
        ldi r1 (BLOCK+HEARD)&255
        ldih r1 (BLOCK+HEARD)>>8
        ldi r0 AFTER
        call hark
        addi r2 -11
        br nonzero worse
        ldi r2 0xd2
        cmp r0 r2
        br nonzero refuse
        ld r0 r3 STAGE
        dbnz r0 sent
        ldi r0 (BLOCK+DATA)&255         ; the SETUP is there
        ldih r0 (BLOCK+DATA)>>8
        st r0 r3 WHERE
        ldi r0 0x4b
        st r0 r3 TOGGLE
        ld r1 r3 LENGTH
        mov r2 r1
        shl r2 1
        shr r2 1
        st r2 r3 LEFT
        br zero last_in
        ldi r0 2
        mov r1 r1
        br negative stage       ; [15]: the data come to the host
chunk:  ld r2 r3 LEFT
        ldi r1 8
        cmp r2 r1
        br negative part
        mov r2 r1
part:   st r2 r3 SIZE
        ldi r0 3
        jmp stage
worse:  jmp fault
sent:   addi r0 -4
        br zero done            ; the status is there
        ld r2 r3 SIZE
        call next
        br nonzero chunk
last_in:
        ldi r0 0x4b
        st r0 r3 TOGGLE
        ldi r0 4
        jmp stage

ask:    ldi r0 0x69
        ldi r2 0xff
        ldih r2 0xff
        call send
        ld r1 r3 WHERE
        ldi r0 AFTER
        call hark
        ld r1 r3 TOGGLE
        cmp r0 r1
        br zero new
        ldi r1 0x88
        xor r0 r1
        ld r1 r3 TOGGLE
        cmp r0 r1
        br zero twice
        ldi r1 0x88
        xor r0 r1
        addi r2 -11
        br nonzero fault
refuse: ldi r1 0x5a
        cmp r0 r1
        br zero nak
        ldi r1 0x1e
        cmp r0 r1
        br nonzero fault
        ldi r1 STALL
        jmp tell
new:    br crcbad fault
        ldi r0 9
        sub r0 r2
        st r0 r3 SIZE
        ldi r0 0xd2
        ldi r2 0
        ldih r2 0x80
        call send
        ld r2 r3 SIZE
        ld r0 r3 STAGE
        ldi r1 4
        sub r0 r1
        br negative data
        br zero status
        call next               ; a report
        ld r0 r3 TOGGLE
        st r0 r3 TOGGLE1
done:   ldi r1 OK
        jmp tell
status: mov r2 r2
        br zero done
long:   ldi r1 LONG
        jmp tell
data:   call next
        br negative long
        br zero last_out
        addi r2 -8
        br nonzero last_out     ; a short one is the last one
        ldi r0 2
        jmp stage
last_out:
        ldi r0 0x4b
        st r0 r3 TOGGLE
        ldi r0 0
        st r0 r3 SIZE
        ldi r0 5
        jmp stage

next:   ld r0 r3 TOGGLE         ; r2 bytes went well. The flags are those of what is left
        ldi r1 0x88
        xor r0 r1
        st r0 r3 TOGGLE
        ld r0 r3 WHERE
        add r0 r2
        st r0 r3 WHERE
        ld r0 r3 DONE
        add r0 r2
        st r0 r3 DONE
        ld r0 r3 LEFT
        sub r0 r2
        st r0 r3 LEFT
        ret

nak:    ldi r1 NAK
        ld r0 r3 STAGE
        addi r0 -6
        br zero tell            ; a poll asks only once
        ld r0 r3 WAITS
        addi r0 -1
        st r0 r3 WAITS
        br zero tell
        jmp later
twice:  br crcbad fault         ; the acknowledge before was lost
        ldi r0 0xd2
        ldi r2 0
        ldih r2 0x80
        call send
fault:  abort
        timer set r0
        ld r0 r3 TRIES
        addi r0 -1
        st r0 r3 TRIES
        br zero lost
later:  call edge               ; again in the next frame. By then every packet is over
        jmp again

lost:   ldi r1 ERROR
        jmp tell

reset:  shl r1 1
        shr r1 1
        addi r1 1
        ldi r0 0
        st r0 r3 DONE
        say 2
hold:   wait flag 0
        dbnz r1 hold
        say 3
        ldi r0 1
        st r0 r3 LIVE
        ldi r2 RECOVERY
calm:   call edge
        dbnz r2 calm
        pins r0
        ldi r1 1<<DP|1<<DM
        and r0 r1
        ldi r1 1<<DM
        cmp r0 r1
        br zero done
        ldi r1 ERROR            ; nobody holds D- high
tell:   ld r0 r3 DONE
        shl r1 12
        or r0 r1
        out r0
        jmp idle
"""
)

# Signal 0 at the start of a frame, signal 1 when it is too late in it for a packet to begin.
FRAMES = """
        ldi r1 OPEN&255
        ldih r1 OPEN>>8
        ldi r2 CLOSED&255
        ldih r2 CLOSED>>8
        timer set r2
frame:  wait timer
        signal 0
        timer add r1
        wait timer
        signal 1
        timer add r2
        jmp frame
"""


# Places in the block of the device. The processor reads from SETUPS on, and writes NEXT0 to REPLY and REPORT to READY in one go
SETUPS, COUNT, RESETS, NEXT0, NEXT1, FROM, LEFT, REPLY, REPORT, READY = 0, 1, 2, 3, 4, 5, 6, 7, 8, 16
REQUEST, TAKEN, ROOM = 40, 72, 64
DEVICE_PLACES = dict(SETUPS=SETUPS, COUNT=COUNT, RESETS=RESETS, NEXT0=NEXT0, NEXT1=NEXT1, FROM=FROM, LEFT=LEFT, REPLY=REPLY, REPORT=REPORT,
                     READY=READY, TOKEN0=17, TOKEN1=18, TOGGLE_IN=19, TOGGLE_OUT=20, TOGGLE1=21, NAME=22, SIZE=23, HEARD=24, REQUEST=REQUEST,
                     TAKEN=TAKEN, ROOM=ROOM)  # fmt: skip
# and in that of the host. The processor writes TOKEN to SETUP + 7 in one go, and TOKEN1 and TOGGLE1
TOKEN, LENGTH, PATIENCE, SETUP, TOKEN1, TOGGLE1, DATA = 0, 1, 2, 3, 11, 12, 40
HOST_PLACES = dict(TOKEN=TOKEN, LENGTH=LENGTH, PATIENCE=PATIENCE, SETUP=SETUP, TOKEN1=TOKEN1, TOGGLE1=TOGGLE1, LIVE=13, DONE=14, WHOM=15,
                   TOGGLE=16, WHERE=17, SIZE=18, STAGE=19, WAITS=20, TRIES=21, LEFT=22, NAME=23, HEARD=24, DATA=DATA)  # fmt: skip


def usb_voice(plus, minus, hertz, broken):
    letters = [("1", "0"), ("0", "1"), ("0", "0"), ("x", "x")]  # K, J, both low, let go
    return voice(10, letters, usb_table(), rate=rate(15e6, hertz), most=8, say=(plus, minus), hear=(plus, minus), poly=0x80050000,
                 residue=0x800D0000, crc_inv=not broken, mute=(3,))  # fmt: skip


def token(address, endpoint=0):
    """The 16 bits after the name of a token, as a word: address, endpoint, and the check sum of 5 bits (8.3.5.1)."""
    field, r = address | endpoint << 7, 31
    for k in range(11):
        r = r << 1 & 31 ^ (5 if (r >> 4 ^ field >> k) & 1 else 0)
    return field | sum((r >> 4 - k & 1 ^ 1) << 11 + k for k in range(5))


def times(hertz):
    bits = lambda n: round(n * hertz / 1.5e6 / 16)
    return {"LONGEST": bits(130), "PATIENT": round(100e-6 * hertz / 16)}


def device(plus=0, minus=1, threads=(0, 1), base=0, hertz=60e6, broken=False):
    """What to load: [(thread, program, names, {data address: words})]. base: a multiple of 64, where 256 words are free.
    broken: the check sum of its data packets is not inverted."""
    names = {"BASE": base, "BLOCK": base + 64, "DP": plus, "DM": minus, "HOME": token(0), "WAIT": 36, "AFTER": 37, **times(hertz), **DEVICE_PLACES}
    block = [0] * 160
    block[SETUPS] = 0x100
    return [(threads[0], DEVICE, names, {base: usb_voice(plus, minus, hertz, broken), base + 64: block}), (threads[1], WATCH, names, {})]


def host(plus=0, minus=1, threads=(0, 1), base=0, hertz=60e6, broken=False):
    """The same for the host. It uses the signals 0 and 1. After base + 104 is room for the data of a transfer and 11 words more."""
    frame, late = round(hertz / 16e3), round(250e-6 * hertz / 16)
    names = {"BASE": base, "BLOCK": base + 64, "DP": plus, "DM": minus, "AFTER": 41, "RECOVERY": 12, "OPEN": frame - late, "CLOSED": late,
             "OK": OK, "NAK": NAK, "STALL": STALL, "ERROR": ERROR, "LONG": LONG, **times(hertz), **HOST_PLACES}  # fmt: skip
    return [(threads[0], HOST, names, {base: usb_voice(plus, minus, hertz, broken)}), (threads[1], FRAMES, names, {})]


# ---- What a processor does behind the device. usb_host.md has it in words ------------------------------------


def reply(block, data=b"", tokens=None, place=256):
    """{offset in the block or place in data memory: words}, for the SETUP that `block` was read after. data: None is STALL, empty is
    the status of a request without data. tokens: (token0, token1) that count when the status is over."""
    flags = 1 if data is None else 2 if tokens else 0
    first, second = tokens or (0, 0)
    return (place, list(data or b"")), (NEXT0, [first, second, place, len(data or b""), block[SETUPS] & 0xFF00 | flags])


def report(data):
    """The words for REPORT: up to 8 bytes for endpoint 1. Write them when READY is 0. None: endpoint 1 says STALL."""
    return [0] * 8 + [0x8000] if data is None else [*data, *[0] * (8 - len(data)), 0x10 | len(data)]


class Mouse:
    """A boot mouse with three buttons (HID 1.11, appendix B.2 and E.10), as an example of the functions behind the device."""

    REPORT = bytes.fromhex("05010902a1010901a10005091901290315002501950375018102950175058101050109300931"
                           "1581257f750895028106c0c0")  # fmt: skip
    HID = bytes([9, 0x21, 0x11, 1, 0, 1, 0x22, len(REPORT), 0])
    DEVICE = bytes([18, 1, 0x10, 1, 0, 0, 0, 8, 0x09, 0x12, 1, 0, 0, 1, 0, 0, 0, 1])                  # 1209:0001 is for tests only
    CONFIGURATION = bytes([9, 2, 34, 0, 1, 1, 0, 0x80, 50, 9, 4, 0, 0, 1, 3, 1, 2, 0]) + HID + bytes([7, 5, 0x81, 3, 8, 0, 10])

    def __init__(self):
        self.reset()
        self.now = bytes(3)                     # buttons, x, y

    def reset(self):
        self.address = self.configuration = self.halted = 0
        self.protocol = 1

    def tokens(self):
        return token(self.address), token(self.address, 1) if self.configuration else 0

    def request(self, setup):
        """(bytes or None, tokens or None): what `reply` needs. None is STALL."""
        kind, name, value, index, length = setup[0], setup[1], setup[2] | setup[3] << 8, setup[4] | setup[5] << 8, setup[6] | setup[7] << 8
        ready, whom = self.configuration and index == 0, index & 0x7F
        data = None
        if kind == 0x80 and name == 6:
            data = {0x100: self.DEVICE, 0x200: self.CONFIGURATION}.get(value)
        elif kind == 0x81 and name == 6 and index == 0:
            data = {0x2100: self.HID, 0x2200: self.REPORT}.get(value)
        elif kind == 0x80 and name == 0:
            data = bytes(2)
        elif kind == 0x81 and name == 0 and ready:
            data = bytes(2)
        elif kind == 0x82 and name == 0 and (whom == 0 or index == 0x81 and self.configuration):
            data = bytes([self.halted if whom else 0, 0])
        elif kind == 0x80 and name == 8:
            data = bytes([self.configuration])
        elif kind == 0x81 and name == 10 and ready:
            data = bytes(1)
        elif kind == 0xA1 and name == 1 and ready and value >> 8 == 1:
            data = self.now
        elif kind == 0xA1 and name == 2 and ready:
            data = bytes(1)
        elif kind == 0xA1 and name == 3 and ready:
            data = bytes([self.protocol])
        if data is not None:
            return data[:length], None
        if length == 0 and kind == 0 and name == 5 and value < 128:
            self.address = value
            return b"", self.tokens()
        if length == 0 and kind == 0 and name == 9 and value < 2:
            self.configuration, self.halted = value, 0
            return b"", self.tokens()
        if length == 0 and kind == 1 and name == 11 and ready and value == 0:
            return b"", self.tokens()
        if length == 0 and kind == 2 and name in (1, 3) and value == 0 and (whom == 0 or index == 0x81 and self.configuration):
            if whom:
                self.halted = int(name == 3)
            return b"", self.tokens()           # they also begin again with DATA0
        if length == 0 and kind == 0x21 and name == 10 and ready and value >> 8 == 0:
            return b"", None                    # SET_IDLE for ever: a report only when something changed
        if length == 0 and kind == 0x21 and name == 11 and ready and value < 2:
            self.protocol = value
            return b"", None
        return None, None


# ---- and behind the host -----------------------------------------------------------------------------------


def control(address, setup, patience=500):
    """The words for TOKEN to SETUP + 7. patience: frames of 1 ms that one packet may be answered with NAK."""
    length = setup[6] | setup[7] << 8
    return [token(address), length | (setup[0] & 0x80) << 8, patience, *setup]


def answer(word):
    """(code, bytes that came or went) of a word in the mailbox of the host."""
    return word >> 12, word & 0xFFF
