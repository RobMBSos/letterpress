# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""STEP and DIR for the driver of a stepper motor (TI DRV8825 and alike). One thread and two pins for each motor.

Host: writes a list of moves into the data memory, each with steps, direction, interval and change of the interval,
and then one word that starts the list. It gets a status and the position, and can read the position at any time.
Chip: times every step to one clock, for a whole list without the host, up to 250 000 steps a second.
Up to four motors, one on each thread. Any motor can run beside any other.
Left out: a stop in the middle of a move that slows down first. Outside: the driver and its straps.

A step is a letter of sixteen ticks of 0.2 us: DIR takes its level, STEP is high from tick 5 to 14, then low.
"""

from alphabet import PLAIN, rate, voice
from programs import BEGIN

FASTEST = 15                    # the shortest interval, in units of 16 clocks: 4 us
SLOW = 32768                    # units in one count of the third word of a move

MOTOR = (
    BEGIN
    + f"""
        ldi r3 V&255
        ldih r3 V>>8
        ldi r0 0
        st r0 r3 0      ; the position
        say 0           ; both wires rest low
list:   in r1           ; [15:10] moves, [9:0] where the first one is
        mov r0 r1
        shr r0 10
        br zero done
        st r0 r3 1      ; moves to go
        ldi r0 0
        timer set r0
move:   ld r2 r1 1      ; the interval
        mov r2 r2
        br negative refuse
        ldi r0 {FASTEST}
        cmp r2 r0
        br negative refuse
        ld r0 r1 0
        shl r0 1
        shr r0 1
        br zero pause
        st r0 r3 2      ; steps to go
step:   call wait
        ld r0 r1 0
        mov r0 r0
        br negative up
        say 1
        ld r0 r3 0
        addi r0 -1
        jmp moved
up:     say 2
        ld r0 r3 0
        addi r0 1
moved:  st r0 r3 0
        ld r0 r1 3      ; the interval changes, but it never leaves its range
        add r0 r2
        addi r0 {-FASTEST}
        mov r0 r0
        br negative keep
        addi r0 {FASTEST}
        mov r0 r0
        br negative keep
        mov r2 r0
keep:   ld r0 r3 2
        addi r0 -1
        st r0 r3 2
        br nonzero step
next:   addi r1 4
        ld r0 r3 1
        addi r0 -1
        st r0 r3 1
        br nonzero move
done:   wait voice      ; the last pulse is over
        ldi r0 0
answer: out r0
        ld r0 r3 0
        out r0
        jmp list
refuse: wait voice
        ldi r0 1
        jmp answer
pause:  call wait
        jmp next

wait:   ld r0 r1 2      ; the long part first, so that the last wait is the same for every step
        mov r0 r0
        br zero short
        ldi r3 0
        ldih r3 128
long:   timer add r3
        wait timer
        dbnz r0 long
        ldi r3 V&255
        ldih r3 V>>8
short:  timer add r2
        wait timer
        ret
"""
)


def move(steps, interval, change=0):
    """The four words of one move. `steps` is signed, 0 is a pause of one interval. `interval` is in units of
    16 clocks, 0.2667 us at 60 MHz. After every step the interval gets longer by `change`."""
    if not -32768 < steps < 32768:
        raise ValueError("a move has at most 32767 steps")
    slow = max(0, (interval - FASTEST) // SLOW)
    return [(steps > 0) << 15 | abs(steps), interval - slow * SLOW, slow, change & 0xFFFF]


def start(address, moves):
    """The word that starts a list of 1 to 63 moves at `address`."""
    return moves << 10 | address


def parts(step=0, direction=1, thread=0, base=None, wrong=False, clock=60e6):
    """What to load for one motor: [(thread, program, names, {data address: words})].
    `wrong` moves DIR too late: it changes 0.2 us before STEP rises."""
    base = 64 * thread if base is None else base
    high = "0" + "1" * 10 + "0" if wrong else "0000" + "1" * 10 + "00"
    letters = [("0", "0"), (high, "0"), (high, "1")]
    alphabet = voice(16, letters, PLAIN, rate=rate(clock / 12, clock), track=False, say=(step, direction))
    return [(thread, MOTOR, {"BASE": base, "V": base + 59}, {base: alphabet})]
