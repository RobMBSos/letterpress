#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The two programs of the page, assembled, and the words of some alphabets to check the page with."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from alphabet import PLAIN, voice  # noqa: E402
from asm import assemble  # noqa: E402
from programs import LOADER  # noqa: E402

SEND = """
        ldi r1 0        ; the alphabet of this voice
        call teach
        say 3
send:   in r0           ; a byte from the host
        putl r0
        say 2           ; start
        spell 8         ; eight letters, one for each bit
        say 3 3 3       ; rest
        jmp send
"""
HEAR = """
        ldi r1 64
        call teach
again:  hunt 4 1        ; find the start letter
        read 8          ; eight letters
        geth r0 pop
        wear r1         ; wrong ticks of the worst letter
        shr r0 8
        shl r1 8
        or r0 r1
        br bad lost
        out r0          ; the byte and its wear, to the host
        jmp again
lost:   stat r2         ; a letter that is in no drawing
        shr r2 6
        ldi r3 63
        and r2 r3
        ldi r3 8
        sub r3 r2       ; letters that are still to come
skip:   ldi r1 LETTER&255
        ldih r1 LETTER>>8
        timer set r1
        wait timer
        dbnz r3 skip
        ldi r0 0
        ldih r0 0x80
        out r0
        jmp again
"""


def main():
    loader, names = assemble(LOADER, 0)
    teach = {"teach": names["teach"]}
    send, _ = assemble(SEND, len(loader), teach)
    start = len(loader) + len(send)
    hear, where = assemble(HEAR, start, {**teach, "LETTER": 0})
    sets = [
        (8, [("0", "x"), ("1", "x"), ("0", "x"), ("1", "x")], dict(rate=8192, most=3, say=(8, 9), hear=(8, 9), mute=(2, 3))),
        (6, [("111000", "000111"), ("000111", "111000"), ("11x000", "0w")], dict(rate=0, most=2, track=False, mask=0x1E001E)),
        (16, [("0110", "1"), ("1", "01")], dict(rate=77, most=15, calm=3)),
    ]
    print(json.dumps({
        "code": loader + send + hear, "send": len(loader), "hear": start,
        "hunt": where["again"], "letter": where["skip"],
        "source": {"send": SEND.strip("\n"), "hear": HEAR.strip("\n"), "load": LOADER.strip("\n")},
        "check": [{"length": n, "letters": d, "set": s, "words": voice(n, d, PLAIN, **s)} for n, d, s in sets],
    }))


if __name__ == "__main__":
    main()
