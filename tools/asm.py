#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Assembler for Letterpress threads. One instruction per line, ; starts a comment.

    from asm import assemble
    words, labels = assemble(source, origin=0, names={"BAUD": 115200})

On the command line: asm.py program.lp [origin], which prints address, word and source.
"""
import re
import sys

CONDITIONS = "always zero nonzero bad good crcok crcbad in out negative break busy flag0 flag1 flag2 flag3".split()  # fmt: skip
ALU = {"mov": 0, "add": 1, "sub": 2, "and": 3, "or": 4, "xor": 5, "cmp": 9, "swap": 10, "not": 11}
MOVE = {"in": 4, "out": 5, "stat": 6, "pins": 7, "time": 8, "wear": 9, "crcl": 10, "crch": 11}


class AsmError(Exception):
    pass


def assemble(source, origin=0, names=None):
    names = dict(names or {})
    lines, pc = [], origin
    for number, raw in enumerate(source.splitlines(), 1):
        text = raw.split(";")[0].strip()
        while found := re.match(r"(\w+):\s*(.*)", text):
            if found[1] in names:
                raise AsmError(f"line {number}: {found[1]} is defined twice")
            names[found[1]] = pc
            text = found[2]
        if found := re.match(r"(\w+)\s*=\s*(.+)", text):
            names[found[1]] = value(found[2], names, number)
            continue
        if text:
            lines.append((number, pc, text))
            pc += 1
    if pc > 512:
        raise AsmError(f"the program ends at word {pc}, the memory has 512")
    words = []
    for number, pc, text in lines:
        try:
            words.append(encode(text.replace(",", " ").split(), pc, names, number))
        except (AsmError, KeyError, IndexError, ValueError) as error:
            if isinstance(error, AsmError):
                raise
            raise AsmError(f"line {number}: cannot read '{text}' ({error})") from None
    return words, names


def value(text, names, number):
    """A number, a name, or a sum, product or shift of them."""
    if not re.fullmatch(r"[\w\s+*/()<>&|-]+", text):
        raise AsmError(f"line {number}: cannot read the value '{text}'")
    try:
        return int(eval(text, {"__builtins__": {}}, names))
    except Exception:
        raise AsmError(f"line {number}: unknown name or value in '{text}'") from None


def encode(f, pc, names, number):
    op, args = f[0], f[1:]
    flags = {a for a in args if a in ("x", "crc", "sendcrc", "raw", "pop", "+")}
    args = [a for a in args if a not in flags]

    def num(text, low, high, what="value"):
        v = value(text, names, number)
        if not low <= v <= high:
            raise AsmError(f"line {number}: {what} {v} is outside {low} to {high}")
        return v

    def reg(text):
        if not re.fullmatch(r"r[0-3]", text):
            raise AsmError(f"line {number}: {text} is not a register")
        return int(text[1])

    def offset(text):
        return num(f"{text}-{pc}", -128, 127, "branch distance") & 0xFF

    on = lambda flag: int(flag in flags)
    if op == "say":
        if not 1 <= len(args) <= 3:
            raise AsmError(f"line {number}: say takes one to three letters")
        a = [num(t, 0, 7, "letter") for t in args] + [0, 0]
        return (len(args) - 1) << 10 | on("x") << 9 | a[0] << 6 | a[1] << 3 | a[2]
    if op == "spell":
        return 1 << 12 | (num(args[0], 1, 32, "bit count") - 1) << 7 | on("x") << 6 | on("crc") << 5 | on("sendcrc") << 4  # fmt: skip
    if op == "read":
        return 2 << 12 | (num(args[0], 1, 32, "bit count") - 1) << 7 | on("raw") << 6 | on("crc") << 5  # fmt: skip
    if op == "sync":
        return 2 << 12 | num(args[0], 0, 7) << 9 | 1 << 6 | 1 << 4 | num(args[1], 0, 7)
    if op == "hunt":
        return 3 << 12 | num(args[0], 1, 255, "letter mask") << 4 | num(args[1], 0, 15, "distance")
    if op == "br" and args[0] == "flag":  # br flag 2 label, the same as br flag2 label
        return 4 << 12 | 12 + num(args[1], 0, 3, "signal") << 8 | offset(args[2])
    if op == "br":
        return 4 << 12 | CONDITIONS.index(args[0]) << 8 | offset(args[1])
    if op in ("bl", "bnl"):
        return 5 << 12 | (op == "bnl") << 11 | num(args[0], 0, 7) << 8 | offset(args[1])
    if op == "ldi":
        return 6 << 12 | reg(args[0]) << 10 | num(args[1], 0, 255)
    if op == "ldih":
        return 6 << 12 | reg(args[0]) << 10 | 1 << 8 | num(args[1], 0, 255)
    if op == "addi":
        return 6 << 12 | reg(args[0]) << 10 | 2 << 8 | num(args[1], -128, 127) & 0xFF
    if op in ALU:
        second = args[1] if len(args) > 1 else args[0]
        return 7 << 12 | reg(args[0]) << 10 | reg(second) << 8 | ALU[op] << 4
    if op in ("shl", "shr"):
        return 7 << 12 | reg(args[0]) << 10 | (6 if op == "shl" else 7) << 4 | num(args[1], 0, 15)
    if op in ("ld", "st"):
        at = num(args[2], 0, 63) if len(args) > 2 else 0
        return (8 if op == "ld" else 9) << 12 | reg(args[0]) << 10 | reg(args[1]) << 8 | on("+") << 7 | at  # fmt: skip
    if op in ("getl", "geth"):
        return 10 << 12 | reg(args[0]) << 10 | (op == "geth") << 6 | on("pop") << 5
    if op in ("putl", "puth"):
        return 10 << 12 | reg(args[0]) << 10 | (2 + (op == "puth")) << 6
    if op in MOVE:
        return 10 << 12 | reg(args[0]) << 10 | MOVE[op] << 6
    if op == "wait":
        late = int(args[-1] == "timer" and args[0] != "timer")
        if args[0] == "pin":
            return 11 << 12 | late << 9 | num(args[2], 0, 1) << 8 | num(args[1], 0, 15, "pin")
        if args[0] == "timer":
            return 11 << 12 | 1 << 10
        if args[0] == "flag":
            return 11 << 12 | 2 << 10 | num(args[1], 0, 3)
        if args[0] == "voice":
            return 11 << 12 | 3 << 10
        if args[0] == "break":
            return 11 << 12 | 3 << 10 | late << 9 | 1 << 8
        raise AsmError(f"line {number}: cannot wait for '{args[0]}'")
    if op == "dbnz":
        return 12 << 12 | reg(args[0]) << 10 | offset(args[1])
    if op == "cfg":
        if args[1].startswith("["):
            return 13 << 12 | reg(args[0]) << 10 | reg(args[1].strip("[]")) << 8 | 1 << 3
        return 13 << 12 | reg(args[0]) << 10 | num(args[1], 0, 63) << 4
    if op in ("jmp", "call"):
        return 14 << 12 | (op == "call") << 10 | num(args[0], 0, 511, "address")
    if op == "ret":
        return 14 << 12 | 2 << 10
    if op == "timer":  # timer set r1, timer add r1, and the same with watch
        mode = {"set": 0, "add": 1}[args[0]]
        return 14 << 12 | 3 << 10 | mode << 9 | (args[-1] == "watch") << 8 | reg(args[1])
    if op == "halt":
        return 15 << 12
    if op == "crc":
        return 15 << 12 | 1 << 8 | (num(args[0], 1, 32, "CRC width") - 1)
    if op == "crczero":
        return 15 << 12 | 1 << 8 | 1 << 5
    if op == "state":
        return 15 << 12 | 2 << 8 | num(args[0], 0, 15)
    if op == "abort":
        return 15 << 12 | 3 << 8
    if op == "signal":
        return 15 << 12 | 4 << 8 | num(args[0], 0, 3)
    if op == "pin":  # pin 5 low, pin 5 high, pin 5 release
        levels = {"low": 2, "high": 3, "release": 1}
        return 15 << 12 | 5 << 8 | levels[args[1]] << 4 | num(args[0], 0, 13, "pin")
    raise AsmError(f"line {number}: unknown instruction '{op}'")


if __name__ == "__main__":
    start = int(sys.argv[2], 0) if len(sys.argv) > 2 else 0
    try:
        code, _ = assemble(open(sys.argv[1]).read(), start)
    except AsmError as error:
        sys.exit(str(error))
    for at, word in enumerate(code, start):
        print(f"{at:03x} {word:04x}")
