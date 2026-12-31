# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""DCF77, active-high envelope on P8. Separate roles, thread 0 at 1600 Hz.
Host supplies minute bits and checks received parity. Chip times each mark,
recognises the minute gap and logs mark widths. No radio, carrier or
calendar validation on the chip.
"""


def encode(when, weather=0, call=False, summer=False, change=False, announce=False):
    """Local time in the following minute. A1, A2 are caller decisions."""
    bits = [0] + [(weather >> i) & 1 for i in range(14)]
    bits += list(map(int, (call, change, summer, not summer, announce, True)))

    def bcd(value, size):
        v = (value // 10) * 16 + value % 10
        bits.extend(v >> k & 1 for k in range(size))

    bcd(when.minute, 7)
    bits.append(sum(bits[21:]) & 1)
    bcd(when.hour, 6)
    bits.append(sum(bits[29:]) & 1)
    bcd(when.day, 6)
    bcd(when.isoweekday(), 3)
    bcd(when.month, 5)
    bcd(when.year % 100, 8)
    bits.append(sum(bits[36:]) & 1)
    return bits


def records(minutes):
    data = []
    for bits, leap in minutes:
        assert len(bits) == 59 and (not leap or bits[19])
        data.extend(bits)
        if leap:
            data.append(0)
        data.append(2)
    assert 0 < len(data) <= 1024
    return data


def sender(broken=False):
    return f"""
        pin 8 low
        in r2
        ldi r1 0
        ldi r3 100
        timer set r3
next:   ld r0 r1 +
        addi r0 -2
        shl r0 0
        br zero gap
        addi r0 1
        br zero one
        ldi r0 {15 if broken else 10}
        jmp send
one:    ldi r0 20
send:   wait timer
        pin 8 high
        timer add r0
        ldi r3 100
        sub r3 r0
        wait timer
        pin 8 low
        timer add r3
        jmp done
gap:    ldi r3 100
        timer add r3
done:   dbnz r2 next
        wait timer
        out r2
        halt
"""


def clock(broken=False):
    return f"""
        ldi r2 0
        st r2 r2
        wait pin 8 0
        time r3
        wait pin 8 1
        time r0
        mov r1 r0
        sub r0 r3
        mov r3 r1
        addi r0 -95
        shl r0 0
        br negative again
        jmp gap
again:  wait pin 8 0
        wait pin 8 1
        time r0
        mov r1 r0
        sub r0 r3
        mov r3 r1
        addi r0 -100
        addi r0 -2
        shl r0 0
        br negative short
        br zero short
        addi r0 -96
        shl r0 0
        br negative bad
        addi r0 -4
        shl r0 0
        br zero gap
        br negative gap
        jmp bad
short:  addi r0 4
        shl r0 0
        br negative bad
        ldi r1 0
        jmp width
gap:    ldi r1 0
        ldih r1 1
        jmp width
bad:    ldi r1 0
        ldih r1 2
width:  wait pin 8 0
        time r0
        sub r0 r3
        addi r0 {5 if broken else 0}
        add r0 r1
        addi r2 1
        st r0 r2
        ldi r1 0
        st r2 r1
        mov r0 r2
        addi r0 1
        shr r0 10
        br zero again
        halt
"""


CLOCK = clock()


def minutes(log):
    """Close each minute on the next gap. Discard unsynchronised fragments."""
    bits = None
    for word in log:
        gap, width = divmod(word, 256)
        if gap == 1:
            if bits is not None and (len(bits) == 59 or
                                     (len(bits) == 60 and bits[19] and not bits[-1])):
                if (not bits[0] and bits[20] and bits[17] != bits[18] and
                        all(sum(bits[a:b]) % 2 == 0 for a, b in ((21, 29), (29, 36), (36, 59)))):
                    yield bits[:59], len(bits) == 60
            bits = []
        if gap > 1 or min(abs(width - 10), abs(width - 20)) > 2:
            bits = None
        if bits is not None:
            bits.append(int(width > 15))
