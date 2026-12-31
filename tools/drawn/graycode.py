# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Reflected Gray code, 2..8 bits on P0 upwards. Separate source and
counter, each on thread 0. Host supplies timed moves from zero or a
Gray-to-position table. Counter reports a signed displacement modulo
65536 at DATA 0 and sticks at the first invalid move with DATA 1 set.
No index pulse, contact filtering or voice needed.
"""


def gray(position):
    return position ^ (position >> 1)


def moves(n, steps):
    """Pairs (direction +/-1, clocks before step). Round cumulative times."""
    assert 2 <= n <= 8 and 1 <= len(steps) <= 512
    position = elapsed = mark = 0
    data = []
    for direction, clocks in steps:
        assert direction in (-1, 1)
        new = (position + direction) % (1 << n)
        bit = (gray(position) ^ gray(new)).bit_length() - 1
        elapsed += clocks
        when = round(elapsed / 16)
        assert 6 <= when - mark <= 32767
        data.extend([when - mark, (bit * 2 + (gray(new) >> bit & 1)) << 12])
        mark, position = when, new
    return data


def source(n, broken=False):
    """A balanced branch tree selects one of sixteen PIN instructions."""
    assert 2 <= n <= 8

    def choose(prefix):
        if len(prefix) == 4:
            code = int(prefix, 2)
            level = "high" if (code & 1) ^ broken else "low"
            return f"pin {code // 2} {level}\njmp done\n"
        return (f"shl r0 {int(bool(prefix))}\nbr negative b{prefix}1\n" +
                choose(prefix + "0") + f"b{prefix}1: " + choose(prefix + "1"))

    return "".join(f"pin {i} low\n" for i in range(n)) + """
        in r2
        ldi r1 0
        timer set r1
next:   ld r3 r1 +
        timer add r3
        ld r0 r1 +
        wait timer
""" + choose("") + """
done:   dbnz r2 next
        out r2
        halt
"""


def table(n):
    assert 2 <= n <= 8
    # Positions scaled to wrap in 16 bits. Ignore unused inputs.
    words = [0] * (1 << n)
    for p in range(len(words)):
        words[gray(p)] = p << (16 - n)
    return words * (256 // len(words))


def counter(n, broken=False):
    assert 2 <= n <= 8
    return f"""
        ldi r2 0
        ldi r3 0
        st r2 r3 1
        pins r1
        ldih r1 1
        ld r1 r1
save:   ldi r3 0
        st r2 r3
poll:   pins r0
        ldih r0 1
        ld r0 r0
        cmp r0 r1
        br zero poll
        sub r1 r0
        mov r3 r1
        mov r1 r0
        ldi r0 0
        ldih r0 {1 << (8 - n)}
        cmp r3 r0
        br zero down
        add r3 r0
        br nonzero fault
        addi r2 {-1 if broken else 1}
        jmp save
down:   addi r2 {1 if broken else -1}
        jmp save
fault:  ldi r0 1
        ldi r3 0
        st r0 r3 1
        halt
"""
