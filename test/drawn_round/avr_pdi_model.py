# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""PDI of AVR XMEGA: PDI_CLK from the programmer, PDI_DATA both ways. Times are in ps, a trace is [(ps, level), ...].

read(clk, data)                  what was said on the two wires, as the sigrok decoder names it: a list of texts, or Wrong
wave(ops, period, memory)        a whole session of our own programmer and target, right: (clk, data, programmer, target)
Target(memory)                   the device: step(ps, clk, data) gives what it drives. heard, memory, errors, state
Programmer(ops, period)          the tool, makes the clock: step(ps, data) gives (clk, what it drives). results, errors
join(ps, a, b)                   the level of the data wire for two drivers. It keeps the last level when nobody drives

A side drives 0 or 1, or None when it lets go. Give a device None when the chip does not drive. Call step at every change of
the wires and when `due` comes. An op for the programmer is a tuple:
("lds", asize, dsize, address) ("sts", asize, dsize, address, value) ("ld", mode, size) ("st", mode, size, value)
("ldcs", register) ("stcs", register, value) ("repeat", size, count) ("key",) ("break", bits) ("idle", bits) ("bad", byte, fault)
sizes are 1 to 4, mode is "*", "*++" or "ptr". After ("repeat", ...) an "ld" gives a list and an "st" takes one.

Sources: [M] Atmel XMEGA AU manual 8331F, 32.3 to 32.8, pages 394 to 406. [D] data sheet ATxmega128A4U, table 36-18 (reset
pulse). They give no set-up time and no highest speed, so the model only asks that data stand still while the clock is high."""

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from standards import Wrong, need  # noqa: E402

NS, US = 1000, 1_000_000
RESET = 1000 * NS                                          # data high before the first clock, at least, [D] tEXT, its maximum
SOON = 100 * US + 95 * NS                                  # and at most, [M] 32.3.1 with the shortest tEXT
SLOWEST = 100 * US                                         # a period of the clock, "approximately 10 kHz", [M] 32.3.2
WAKE = 16                                                  # clocks with data high, [M] 32.3.1
BREAK = 12                                                 # bits of 0, [M] 32.3.3
GUARD = (128, 64, 32, 16, 8, 4, 2, 2)                      # idle bits, [M] table 32-1
KEY = 0x1289AB45CDD888FF                                   # [M] 32.5.3
NAMES = ("LDS", "LD", "STS", "ST", "LDCS", "REPEAT", "STCS", "KEY")                            # [M] figure 32-14
MODES = {"*": 0, "*++": 1, "ptr": 2}
SHOWN = ("*(ptr)", "*(ptr++)", "ptr", "ptr++ (rsv)")       # the words of the decoder
REGISTERS = ("status", "reset", "ctrl")


def frame(byte, spoil=None):
    bits = [0] + [byte >> k & 1 for k in range(8)] + [bin(byte).count("1") & 1, 1, 1]
    if spoil in ("parity", "stop", "stop 2"):
        bits[{"parity": 9, "stop": 10, "stop 2": 11}[spoil]] ^= 1
    return bits


def check_frame(bits):
    need(sum(bits[1:10]) % 2 == 0, f"wrong parity in {bits}")
    need(bits[10] and bits[11], f"a stop bit is 0 in {bits}")
    return sum(b << k for k, b in enumerate(bits[1:9]))


def shape(byte, repeat=0):
    """What follows an instruction: the sizes that the programmer writes and those that the target answers."""
    op, a, b = byte >> 5, (byte >> 2 & 3) + 1, (byte & 3) + 1
    need(not byte & 0x10, f"bit 4 is set in the instruction {byte:02x}")
    if op == 0:
        return [a], [b]
    if op == 2:
        return [a, b], []
    if op in (1, 3):
        need(byte >> 2 & 3 != 3, "ptr++ is reserved")
        sizes = [b] * (repeat + 1)
        return (sizes, []) if op == 3 else ([], sizes)
    if op in (4, 6):
        need(byte & 15 < 3, f"register {byte & 15} is reserved")
        return ([1], []) if op == 6 else ([], [1])
    need(not byte & 12 and (op == 5 or not byte & 3), f"reserved bits in the instruction {byte:02x}")
    return ([b], []) if op == 5 else ([8], [])


def words(byte):
    op = byte >> 5
    return " ".join([NAMES[op]] + ([SHOWN[byte >> 2 & 3]] if op in (1, 3) else [REGISTERS[byte & 15]] if op in (4, 6) else []))


# ---- Listening to both sides ---------------------------------------------------------------------

def sample(clk, data):
    """The data at each rising edge. Data may not change while the clock is high, [M] 32.3.4."""
    events = sorted([(ps, 0, v) for ps, v in clk] + [(ps, 1, v) for ps, v in data])
    c = d = None
    out, rose = [], None
    for ps, which, v in events:
        if which:
            need(c != 1 or v == d or not out, f"data change at {ps} while the clock is high")
            d = v
        else:
            if v and c == 0:
                need(rose is None or ps - rose <= SLOWEST, f"no clock for {(ps - (rose or 0)) / US:.1f} us, that switches PDI off")
                rose = ps
                out.append(d)
            c = v
    return out


def read(clk, data):
    bits = sample(clk, data)
    need(len(bits) > WAKE and all(bits[:WAKE]), "no 16 clocks with data high at the start")
    out, k, say, left, repeat = [], 0, None, [], 0
    value = got = op = 0
    while k < len(bits):
        if bits[k]:
            k += 1
            continue
        zeros = next((n for n, b in enumerate(bits[k:]) if b), len(bits) - k)
        if zeros >= BREAK:
            out.append(((say + " ") if say else "") + "BREAK")
            say, left, repeat, k = None, [], 0, k + zeros
            continue
        part = bits[k : k + 12]
        need(len(part) == 12, "the record ends inside a frame")
        byte, k = check_frame(part), k + 12
        if say is None:
            need(not repeat or byte >> 5 in (1, 3), f"REPEAT before {words(byte)}")
            writes, reads = shape(byte, repeat)
            say, left, value, got, op, repeat = words(byte), writes + reads, 0, 0, byte >> 5, 0
            continue
        value, got = value | byte << 8 * got, got + 1
        if got == left[0]:
            say += f" 0x{value:0{2 * got}x}"
            repeat = value if op == 5 else 0
            left.pop(0)
            value = got = 0
        if not left:
            out.append(say)
            say = None
    need(say is None, f"the record ends inside {say}")
    return out


def join(last, a, b):
    """The bus keeper holds the last level when nobody drives, [M] 32.3.8."""
    if a is not None and b is not None and a != b:
        raise Wrong("two sides drive the data wire against each other")
    return last if a is b is None else b if a is None else a


# ---- The target ------------------------------------------------------------------------------------

class Target:
    """state is off, on or error. lag: from the falling edge to its data. idle: extra idle bits, up to this many before a
    byte. spoil: a fault for its next answers, as in frame(), one for each byte, None for a good one."""

    def __init__(self, memory=None, lag=20 * NS, idle=0, rng=None, spoil=(), base=0x01000000):
        self.memory = memory if memory is not None else {}
        self.lag, self.idle, self.rng, self.spoil, self.base = lag, idle, rng or random.Random(1), list(spoil), base
        self.state, self.errors, self.heard, self.wakes, self.breaks, self.faults = "off", [], [], 0, 0, []
        self.clk, self.line, self.out, self.plan = None, None, None, []
        self.high_since, self.began, self.rose, self.ones, self.zeros = None, None, None, 0, 0
        self.control, self.nvmen, self.reset, self.pointer = 0, 0, 0, 0
        self.broken = self.rest = self.started = False
        self.queue, self.tail, self.want, self.name, self.said = [], 0, None, "", []
        self.clear()

    def clear(self):
        self.bits, self.writes, self.reads, self.op, self.repeat, self.operand = [], [], [], None, 0, []
        self.sending, self.last = False, 1

    @property
    def due(self):
        times = [self.plan[0][0]] if self.plan else []
        if self.state != "off":
            times.append(self.rose + SLOWEST + 1)
        return min(times) if times else None

    def error(self, ps, text):
        self.errors.append(f"{ps}: {text}")

    def step(self, ps, clk, data):
        while self.plan and self.plan[0][0] <= ps:
            self.out = self.plan.pop(0)[1]
        if data is not None and self.out is not None and data != self.out:
            self.error(ps, "both sides drive the data wire")
        line = data if data is not None else self.out if self.out is not None else self.line
        if self.state != "off" and ps - self.rose > SLOWEST:
            self.state = "off"                             # the clock stands still, [M] 32.3.2
            self.plan, self.out, self.high_since = [], None, None
            self.clear()
        moved = line != self.line and self.line is not None
        if moved and self.clk == 1 and clk == 1 and self.state != "off":
            self.error(ps, "data change while the clock is high")
        if moved and self.clk == 0 and clk == 1:
            self.error(ps, "data change with the rising edge")
        if line != self.line:
            self.high_since, self.began = ps if line else None, None
        self.line = line
        if self.clk is not None and clk != self.clk and self.began is None and self.high_since is not None:
            self.began = ps                                # the first edge of the clock since data went high
        if self.clk == 0 and clk == 1:
            self.rise(ps, line)
        elif self.clk == 1 and clk == 0:
            self.fall(ps)
        self.clk = clk
        while self.plan and self.plan[0][0] <= ps:
            self.out = self.plan.pop(0)[1]
        return self.out

    def rise(self, ps, bit):
        if self.state == "off":
            if not bit or self.high_since is None:
                self.ones = 0
                return
            if self.ones == 0:
                since = self.began - self.high_since
                if not RESET <= since <= SOON:
                    if since > SOON:
                        self.error(ps, f"the first clock comes {since / US:.1f} us after data went high, at most 100 are allowed")
                    else:
                        self.error(ps, f"data are high for {since / NS:.0f} ns before the first clock, 1000 are needed")
            elif ps - self.rose > SLOWEST:
                self.error(ps, "a clock below 10 kHz while PDI wakes up")
                self.ones = 0
            self.ones, self.rose = self.ones + 1, ps
            if self.ones == WAKE:
                self.state, self.ones, self.zeros = "on", 0, 0
                self.wakes += 1
                self.control = self.pointer = 0
                self.clear()
            return
        self.rose = ps
        self.zeros = 0 if bit else self.zeros + 1
        if self.sending:
            if self.want is not None and bit != self.want:
                self.fail(ps, "collision")
                self.zeros = 0                             # it begins to receive now, so this BREAK is not seen as one, 32.3.6
            elif self.tail == 0:                           # its last stop bit was taken
                self.sending, self.rest = False, True
            return
        if self.zeros >= BREAK:
            self.broken = True
            return
        if self.broken and bit:
            self.broken, self.state = False, "on"
            self.breaks += 1
            self.heard.append("BREAK")
            self.clear()
            return
        if self.state == "error":
            return
        if self.rest:
            self.rest = False
            if not bit:
                self.error(ps, "no idle bit between the answer and the next frame")
        if self.bits or not bit:
            self.bits.append(bit)
        if len(self.bits) == 12:
            bits, self.bits = self.bits, []
            if any(bits):
                try:
                    self.take(check_frame(bits), ps)
                except Wrong as wrong:
                    self.fail(ps, str(wrong))

    def fail(self, ps, why):
        self.faults.append(f"{ps}: {why}")
        self.state = "error"
        self.plan, self.out = [], None
        self.clear()

    def take(self, byte, ps):
        if self.op is None:
            repeat, self.repeat = self.repeat, 0
            if repeat and byte >> 5 not in (1, 3):
                self.error(ps, f"REPEAT before {words(byte)} is not judged, the manual does not say what it does")
            try:
                self.writes, self.reads = shape(byte, repeat)
            except Wrong as wrong:
                self.error(ps, str(wrong))
                return
            self.op, self.name, self.said = byte, words(byte), []
            if not self.writes:
                self.reply(ps)
            return
        self.operand.append(byte)
        if len(self.operand) < self.writes[0]:
            return
        value, size = int.from_bytes(bytes(self.operand), "little"), self.writes.pop(0)
        self.operand = []
        self.said.append(value)
        self.store(value, size, ps)
        if not self.writes:
            if self.reads:
                self.reply(ps)
            else:
                self.done()

    def done(self):
        self.heard.append((self.name, *self.said))
        self.op = None

    def store(self, value, size, ps):
        op, first = self.op >> 5, len(self.said) == 1
        if op == 5:
            self.repeat = value
        elif op == 7:
            if value != KEY:
                self.error(ps, f"the key {value:016x} is not that of the NVM")
            else:
                self.nvmen = 2
        elif op == 6:
            register = self.op & 15
            if register == 0:
                self.nvmen = 0 if value & 2 else self.nvmen
            elif register == 1:
                self.reset = int(value == 0x59)
            else:
                self.control = value & 7
        elif op in (0, 2) and first or op == 3 and self.op >> 2 & 3 == 2:
            # Only the bytes that came are written, [M] 32.6.2.
            self.pointer = self.pointer & ~((1 << 8 * size) - 1) | value
        else:
            for k in range(size):
                self.memory[self.pointer + k] = value >> 8 * k & 255
            self.access(ps)
            if op == 3 and self.op >> 2 & 3 == 1:
                self.pointer += size

    def access(self, ps):
        if not self.nvmen:
            self.error(ps, "the bus is used before the key")

    def load(self, size, ps):
        op = self.op >> 5
        if op == 4:
            return [(self.nvmen, self.reset, self.control)[self.op & 15]]
        if op == 1 and self.op >> 2 & 3 == 2:
            return list(self.pointer.to_bytes(4, "little")[:size])
        self.access(ps)
        out = [self.memory.get(self.pointer + k, 0xFF) for k in range(size)]
        if op == 1 and self.op >> 2 & 3 == 1:
            self.pointer += size
        return out

    def reply(self, ps):
        """All answers of this instruction in a row, after the guard time."""
        queue = [1] * GUARD[self.control]
        for size in self.reads:
            data = self.load(size, ps)
            self.said.append(int.from_bytes(bytes(data), "little"))
            for byte in data:
                queue += [1] * self.rng.randint(0, self.idle) + frame(byte, self.spoil.pop(0) if self.spoil else None)
        self.queue, self.sending, self.tail, self.want, self.last = queue, True, len(queue), None, 1
        self.done()

    def fall(self, ps):
        if not self.sending:
            if self.out is not None or self.plan:
                self.plan.append((ps + self.lag, None))
            return
        bit = self.queue.pop(0) if self.queue else 1
        self.tail = len(self.queue)
        # It drives for one clock after a change and then leaves the level to the bus keeper, [M] 32.3.8. In the guard
        # time it does not drive at all.
        started = self.started or bit == 0
        self.started = started and self.tail > 0
        self.plan.append((ps + self.lag, bit if bit != self.last else None))
        self.want, self.last = (bit if started else None), bit


# ---- The programmer --------------------------------------------------------------------------------

class Programmer:
    """Begins at `start` with data high, then the clock runs until all is said and `tail` bits more. results: one item for
    each op. guard: what it believes the target waits, follows its own writes to CTRL. early: an answer may not come before."""

    def __init__(self, ops, period, start=0, duty=0.5, lag=None, before=2 * US, idle=0, rng=None, tail=16, patience=64, spoil=None):
        self.ops, self.period, self.duty, self.rng, self.idle = list(ops), period, duty, rng or random.Random(2), idle
        self.lag = period * duty / 4 if lag is None else lag
        need(period <= SLOWEST or spoil == "slow", "a clock below 10 kHz")
        self.clk, self.out, self.results, self.errors = 1, None, [], []
        self.guard, self.repeat, self.tail, self.patience, self.spoil = 128, 0, tail, patience, spoil
        self.queue = [1] * (15 if spoil == "wake" else WAKE)
        self.plan = [(start, "data", 1), (start + before, "clk", 0)]
        self.sizes, self.bits, self.answers, self.waited, self.finished = [], [], [], None, None
        self.line, self.line_clk, self.got, self.fresh, self.expect = None, 1, [], True, None

    @property
    def due(self):
        return self.plan[0][0] if self.plan else None

    def step(self, ps, data):
        """data: the level of the wire, or what the chip drives."""
        while self.plan and self.plan[0][0] <= ps:
            at, what, value = self.plan.pop(0)
            if what == "data":
                self.out = value
                continue
            self.clk = value
            if value:
                self.rise(at, self.wire(data))
                self.plan.append((round(at + self.period * (1 - self.duty)), "clk", 0))
            else:
                bit = self.next_bit()
                if self.finished is not None and self.finished == 0:
                    self.plan = []
                    self.out = 1
                    break
                self.plan.append((round(at + self.lag), "data", bit))
                self.plan.append((round(at + self.period * self.duty), "clk", 1))
            self.plan.sort(key=lambda item: item[0])
        now = self.wire(data)
        if self.sizes and self.line is not None and now != self.line and self.clk == 1 and self.line_clk == 1:
            self.errors.append(f"{ps}: data change while the clock is high")
        self.line, self.line_clk = now, self.clk
        return self.clk, self.out

    def wire(self, data):
        return data if data is not None else self.out if self.out is not None else self.line

    def next_bit(self):
        """What to drive in the next bit: 0, 1, or None while the target has the wire."""
        while not self.queue and not self.sizes and self.finished is None:
            if not self.ops:
                self.finished = self.tail
                break
            self.begin(self.ops.pop(0))
        if self.queue:
            return self.queue.pop(0)
        if self.sizes:
            if self.waited is None:
                self.waited = 0
            return None
        if self.finished:
            self.finished -= 1
        return 1

    def say(self, *data):
        for byte in data:
            self.queue += [1] * self.rng.randint(0, self.idle) + frame(byte)

    def begin(self, op):
        kind, args = op[0], op[1:]
        times, self.repeat = self.repeat + 1, 0
        self.expect = op
        if kind == "break":
            self.queue += [0] * args[0] + [1]
            self.results.append(None)
        elif kind == "idle":
            self.queue += [1] * args[0]
            self.results.append(None)
        elif kind == "bad":
            self.queue += frame(*args)
            self.results.append(None)
        elif kind == "key":
            self.say(0xE0, *KEY.to_bytes(8, "little"))
            self.results.append(None)
        elif kind == "repeat":
            size, count = args
            self.say(0xA0 | size - 1, *count.to_bytes(size, "little"))
            self.repeat = count
            self.results.append(None)
        elif kind == "stcs":
            self.say(0xC0 | args[0], args[1])
            self.guard = GUARD[args[1] & 7] if args[0] == 2 else self.guard
            self.results.append(None)
        elif kind == "sts":
            asize, dsize, address, value = args
            self.say(0x40 | asize - 1 << 2 | dsize - 1, *address.to_bytes(asize, "little"), *value.to_bytes(dsize, "little"))
            self.results.append(None)
        elif kind == "st":
            mode, size, value = args
            values = value if isinstance(value, (list, tuple)) else [value]
            need(len(values) == times, "as many values as REPEAT says")
            self.say(0x60 | MODES[mode] << 2 | size - 1, *(b for v in values for b in v.to_bytes(size, "little")))
            self.results.append(None)
        elif kind == "lds":
            asize, dsize, address = args
            self.say(asize - 1 << 2 | dsize - 1, *address.to_bytes(asize, "little"))
            self.listen([dsize])
        elif kind == "ld":
            self.say(0x20 | MODES[args[0]] << 2 | args[1] - 1)
            self.listen([args[1]] * times)
        elif kind == "ldcs":
            self.say(0x80 | args[0])
            self.listen([1])
        else:
            raise ValueError(kind)

    def listen(self, sizes):
        self.sizes, self.got, self.bits, self.waited, self.fresh, self.answers = sizes, [], [], None, True, []

    def rise(self, ps, bit):
        if self.queue or self.waited is None or not self.sizes:
            return
        if not self.bits and bit:
            self.waited += 1
            if self.waited > self.guard + self.patience:
                self.errors.append(f"{ps}: no answer to {self.expect} after {self.waited} idle bits")
                self.end("no answer")
            return
        if not self.bits and self.fresh:
            self.fresh = False
            if self.waited < self.guard:
                self.errors.append(f"{ps}: the answer begins after {self.waited} idle bits, the guard time is {self.guard}")
        self.bits.append(bit)
        if len(self.bits) < 12:
            return
        self.waited = 0
        try:
            self.got.append(check_frame(self.bits))
        except Wrong as wrong:
            self.errors.append(f"{ps}: {wrong}")
            self.end("fault")
            return
        self.bits = []
        if len(self.got) == self.sizes[0]:
            self.answers.append(int.from_bytes(bytes(self.got), "little"))
            self.got = []
            self.sizes.pop(0)
            if not self.sizes:
                self.end(self.answers if len(self.answers) > 1 else self.answers[0])

    def end(self, result):
        self.results.append(result)
        self.sizes, self.bits, self.got, self.waited = [], [], [], None
        self.queue = [1]                                   # at least one idle bit before the next frame, [M] 32.3.7


def wave(ops, period, memory=None, target=None, **options):
    """Joins both devices. For signals of both, and for a chip that only listens."""
    programmer, target = Programmer(ops, period, **options), target or Target(memory)
    clk, data, mine, yours, line = [(-1, 1)], [(-1, 0)], None, None, 0
    c = 1
    while True:
        times = [due for due in (programmer.due, target.due) if due is not None]
        if programmer.due is None:
            return clk, data, programmer, target
        ps = min(times)
        for _ in range(3):
            c, mine = programmer.step(ps, yours)
            yours = target.step(ps, c, mine)
        now = join(line, mine, yours)
        if now != line:
            data.append((ps, now))
            line = now
        if c != clk[-1][1]:
            clk.append((ps, c))
