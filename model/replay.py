#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Gives the model the pins that the chip had, clock by clock, and says where the two differ.

web/five.mjs writes the pins of a run of the chip: for every clock the byte on ui_in and the byte on
uo_out. This file feeds the same ui_in to the model in letterpress.py and compares what comes out.
The model is loaded through its host pins by the recording itself, so nothing else is told to it.

While it listens, the model also notes for every letter how far the second nearest drawing was. The
chip does not have that number. It is the doubt of a letter: wear says how far the wire was from
the letter that was taken, doubt says how close it came to being another one.

    python3 model/replay.py <folder> <name>     for <folder>/<name>.in and .out, as node web/five.mjs <seed> <folder> writes them

tools/five.sh does both and writes a report.
"""
import os
import sys
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import letterpress  # noqa: E402
from letterpress import COUNT, Letterpress, Voice, pair  # noqa: E402

# The model moves a thread, its voice and its pins in one step. The chip needs a few clocks for the
# same: two flip-flops at every pin, a slot for the address of an instruction, one for the word, one to
# run it, and a register before each output. So the two are given the same events some clocks apart.
# Each number can be tried again with REPLAY_LAGS. With a wrong one the wires or the words of the host
# differ, with these none does. The clocks between a thread and its voice are in letterpress.py.
RESET = 10          # clocks of reset at the start of a recording, before the first clock of the model
WIRES = 3           # the model is given the pins that the chip sees three clocks later
OUT = 2             # and its outputs are the chip's two clocks later
INBOX, RUN = 0, 1   # a word for a thread reaches the model in the clock in which the chip's host port has it, the run
                    # bits one clock later. Both were measured: a program whose first instruction moves a pin, started
                    # and fed at each of the four clocks of a turn.
BOXES, BUSY = 6, 7  # a status read sees the model's mailboxes and its busy voices as they were this many clocks ago,
if os.environ.get("REPLAY_LAGS"):
    WIRES, INBOX, RUN, BOXES, BUSY = map(int, os.environ["REPLAY_LAGS"].split(","))


class Near(int):
    """A number of wrong ticks that remembers how far the second nearest letter was."""

    def __new__(cls, wrong, second):
        self = int.__new__(cls, wrong)
        self.second = second
        return self


def listen_closely():
    """Every voice of the model keeps a list of the letters it judged: clock, letter, wrong ticks, and
    the wrong ticks of the second nearest letter. The model itself is not changed by this."""
    nearest, judge = Voice.nearest, Voice.judge

    def nearest_two(self, window=None):
        wrong, letter = nearest(self, window)
        sample = pair(window or self.window, 0)
        second = 63
        for i, mask, value in self.patterns:
            if i != letter:
                x = (sample ^ value) & mask
                second = min(second, COUNT[x & 255] + COUNT[x >> 8 & 255] + COUNT[x >> 16 & 255] + COUNT[x >> 24])
        return Near(wrong, second), letter

    def judge_and_note(self, distance, letter, final=False):
        if not hasattr(self, "judged_letters"):
            self.judged_letters = []
        self.judged_letters.append((self.clock, letter, int(distance), getattr(distance, "second", 63)))
        return judge(self, distance, letter, final)

    Voice.nearest, Voice.judge = nearest_two, judge_and_note


class Host:
    """The host port of the chip with its own timing, register by register as src/host.sv has it. The
    model has a host port too, but an ideal one: it takes a word in the clock of its last bit."""

    def __init__(self, model):
        self.m = model
        self.count = self.sh_in = self.sh_out = self.space = self.addr = 0
        self.headed = self.dummy = self.reading = False
        self.due = []                                   # things that reach the model some clocks later
        self.in_v = [False] * 4                         # a word for a thread that it has not taken yet
        self.out_d = [0] * 4                            # the last word of each thread for the host
        self.past = deque([(0, 0, (0,) * 4, 0)] * 16, 16)       # mailboxes and busy voices of the last clocks
        self.miso = 0

    def status(self):
        boxes, busy = self.past[-1 - BOXES][0], self.past[-1 - BUSY][1]
        return busy | boxes << 8 | sum(v << 4 + i for i, v in enumerate(self.in_v))

    def reply(self):
        if self.space == 3:
            return self.status() if self.addr & 15 == 1 else self.m.read(3, self.addr & 15)
        if self.space == 2:
            return self.past[-1 - BOXES][2][self.addr & 3]
        return self.m.read(self.space, self.addr)

    def later(self, k, lag, what, thread):
        """Something that reaches the model `lag` clocks from now."""
        if lag:
            self.due.append((k + lag, what, thread))
        else:
            what()

    def clock(self, k, now, before):
        """One clock. now: the three host pins two clocks ago, before: three clocks ago."""
        m = self.m
        while self.due and self.due[0][0] <= k:
            self.due.pop(0)[1]()
        boxes = 0
        for i, t in enumerate(m.threads):
            if t.outbox is not None:
                self.out_d[i] = t.outbox
                boxes |= 1 << i
            if self.in_v[i] and t.inbox is None and not any(d[2] == i for d in self.due):
                self.in_v[i] = False
        self.past.append((boxes, m.read(3, 1) & 0xF00F, tuple(self.out_d)))
        off = now >> 2 & 1
        if off:
            self.count, self.headed, self.dummy, self.sh_out = 0, False, False, 0
        elif now & 1 and not before & 1:
            word = (self.sh_in << 1 | now >> 1 & 1) & 0xFFFF
            whole, th = self.count == 15, self.addr & 3
            if self.headed and self.reading and not self.dummy and self.space == 2 and self.count == 0:
                m.threads[th].outbox = None             # a word is taken when its first bit has been read
            self.count = self.count + 1 & 15
            self.sh_in = word & 0x7FFF
            self.sh_out = self.sh_out << 1 & 0xFFFF
            if whole and not self.headed:
                self.headed = True
                self.dummy = self.reading = bool(word >> 13 & 1)
                self.space, self.addr = word >> 14, word & 4095
            elif whole and self.reading:
                self.dummy = False
                self.sh_out = self.reply()
                if self.space != 2:
                    self.addr = self.addr + 1 & 4095
            elif whole:
                space, addr = self.space, self.addr
                if space != 2:
                    self.addr = addr + 1 & 4095
                if space == 2:
                    if self.in_v[th]:
                        m.errors |= 2
                    else:
                        self.in_v[th] = True
                        self.later(k, INBOX, lambda: m.write(2, th, word), th)
                elif space == 3 and addr & 15 == 0:
                    self.later(k, RUN, lambda: m.write(3, 0, word), None)
                else:
                    m.write(space, addr & 15 if space == 3 else addr, word)
        self.miso = self.sh_out >> 15


def replay(folder, name):
    """The model on the pins of one recording. Returns the clocks, the clocks in which the wires differ,
    every word that the host got from the chip beside the model's, and the letters the model judged."""
    pins_in, pins_out = (Path(folder, f"{name}.{end}").read_bytes() for end in ("in", "out"))
    model = Letterpress()
    host = Host(model)
    last = len(pins_in) - max(WIRES, OUT) - 1
    wires, first, transfers, bits = 0, None, [], None
    for k in range(RESET, last):
        ui = pins_in[k] & 7
        if ui & 4:
            if bits:
                transfers.append(bits)
            bits = None
        elif ui & 1 and not pins_in[k - 1] & 1:         # the host reads its bit here: the chip's, and the model's of the clock before
            bits = bits or ([], [], [])
            for line, bit in zip(bits, (ui >> 1 & 1, pins_out[k] & 1, host.miso)):
                line.append(bit)
        levels, _ = model.step(0x20FF | (pins_in[k + WIRES] >> 3) << 8)
        host.clock(k, pins_in[k - 2] & 7, pins_in[k - 3] & 7)
        if (levels >> 8 & 63) != pins_out[k + OUT] >> 2:
            wires += 1
            first = first or k
    words = []
    number = lambda line, i: int("".join(map(str, line[i : i + 16])), 2)
    for sent, chip, mine in transfers:
        for i in range(16, len(sent) - 15, 16):
            words.append((number(sent, 0), number(chip, i), number(mine, i)))
    heard = [getattr(t.voice, "judged_letters", []) for t in model.threads]
    return {"clocks": last - RESET, "wires": wires, "first": first, "words": words, "heard": heard}


def main():
    listen_closely()
    r = replay(sys.argv[1], sys.argv[2])
    words = sum(1 for w in r["words"] if w[1] != w[2])
    print(f"{r['clocks']:,} clocks. The wires differ in {r['wires']:,} of them, the first at {r['first']}. "
          f"The host read {len(r['words']):,} words, {words:,} differ. Letters judged by each voice: {[len(h) for h in r['heard']]}.")
    sys.exit(1 if r["wires"] or words else 0)


if __name__ == "__main__":
    main()
