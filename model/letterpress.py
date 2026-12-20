# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Clock model of Letterpress, draft 1."""
from collections import deque
from typing import NamedTuple

INPUT_DELAY = 2
FIRST_SLOT = 0
SPI_INPUT_DELAY = 0
WAIT_INPUT_GUARD = INPUT_DELAY
CHIP_DELAY = 1  # clocks of lag that this model does not need: its outputs have one register less
QUEUE_DELAY = 4  # clocks more before a command that speaks begins, found by replay.py: with 0 its first letter came one turn early
HEAR_DELAY = 0  # the same for a command that only hears: 0, 1 and 2 fit every recording, 3 does not
SAID_DELAY = 4  # clocks that a voice stays busy after the last letter it said, besides the lag of its echo: 3 and 4 fit
RESULT_DELAY = 2  # additional clocks after judgment, found by replay.py: with 0 a thread took a result one turn early
WORD = 0xffff
LONG = 0xffffffff
HIGH = 0x3fff
COUNT = [bin(i).count("1") for i in range(256)]


def signed(x, sign=128):
    return (x ^ sign) - sign


def pin(inputs, n):
    return inputs >> n & 1 if n < 13 else 1


def pair(words, i):
    return words[i] | words[i + 1] << 16


class Result(NamedTuple):
    data: int
    bad: bool
    letter: int
    count: int


class Voice:
    def __init__(self):
        self.cfg = [0] * 59
        self.cfg[50] = WORD
        self.tx = self.rx = self.buffer = self.received = self.crc = 0
        self.phase = self.wear = self.last = self.clock = self.votes = self.prev = 0
        self.window = [WORD, WORD]
        self.judged = self.before = (63, 0)  # nearest letter at the last tick, and at the one before
        self.patterns = None
        self.result = None
        self.pending = deque()
        self.brk = False
        self.abort()

    def configure(self, k, value):
        if k < 59:
            # a tick is judged with the words that were there when it came
            if self.judged is None:
                self.judged = self.nearest()
            if isinstance(self.before, list):
                self.before = self.nearest(self.before)
            self.cfg[k] = value
            self.patterns = None

    @property
    def busy(self):
        return self.queue is not None or self.cmd is not None or self.tail or self.clock < self.owed

    @property
    def length(self):
        return (self.cfg[49] & 15) + 1

    def abort(self):
        self.queue = self.cmd = self.result = None
        self.pending.clear()
        self.echoes = deque()
        self.level = [2, 2]
        self.waiting = self.listening = self.locked = self.tail = False
        self.age = self.owed = 0
        self.candidates = []

    def step_crc(self, bit):
        feedback = (self.crc >> 31) ^ bit
        self.crc = (self.crc << 1) & LONG
        if feedback:
            self.crc ^= pair(self.cfg, 51)

    def nearest(self, window=None):
        if self.patterns is None:
            self.patterns = []
            for i in range(8):
                if not self.cfg[58] >> i & 1:
                    continue
                mask = value = 0
                for wire in range(2):
                    drawing = pair(self.cfg, 4*i + 2*wire)
                    for t in range(self.length):
                        code = drawing >> (2*t) & 3
                        if code < 2 and self.cfg[56+wire] >> t & 1:
                            at = 16*wire + t
                            mask |= 1 << at
                            value |= code << at
                self.patterns.append((i, mask, value))
        sample = pair(window or self.window, 0)
        best = (63, 0)
        for i, mask, value in self.patterns:
            x = (sample ^ value) & mask
            d = COUNT[x & 255] + COUNT[x >> 8 & 255] + COUNT[x >> 16 & 255] + COUNT[x >> 24]
            if d < best[0]:
                best = (d, i)
        return best

    def start(self, continuous=False):
        if self.cmd is not None or self.tail or self.queue is None or self.ready > self.clock:
            return
        w, self.queue = self.queue, None
        self.cmd = w
        self.op = w >> 12
        self.echo = self.op < 2 and bool(w & (512 if not self.op else 64))
        self.listening = self.echo or self.op >= 2
        self.sync = self.op == 2 and w & 80 == 80
        self.raw = self.op == 0 or self.op == 2 and bool(w & 64)
        self.left = ((w >> 7) & 31) + 1 if self.op else (w >> 10) + 1
        self.count = self.index = 0
        self.hunt, self.fresh = None, True
        self.data = self.buffer
        if self.op < 2:
            self.locked = False
            if not continuous:
                self.phase = 0
            self.send_letter()
        elif self.op == 3 or not self.locked:
            self.age = 0
            self.candidates = []
            self.locked = self.op == 2

    @property
    def unsaid(self):
        """Bits to go, or a letter without a bit that the last one made necessary."""
        return bool(self.left) or self.op == 1 and not self.cfg[32+self.tx] & 16384

    def send_letter(self):
        if self.op == 0:
            letter = self.cmd >> (6 - 3*self.index) & 7
            self.index += 1
            self.left -= 1
        else:
            mode = self.cfg[49]
            if self.cmd & 16:
                bit = (self.crc >> 31) ^ (mode >> 14 & 1)
            else:
                bit = self.data >> (31 if mode & 8192 else 0) & 1
            row = self.cfg[32+self.tx]
            col = row >> (7*bit)
            letter, self.tx = col & 7, col >> 3 & 15
            if row & 16384:
                self.left -= 1
                self.data = (self.data << 1 & LONG) if mode & 8192 else self.data >> 1
                if self.cmd & 16:
                    self.crc = self.crc << 1 & LONG
                elif self.cmd & 32:
                    self.step_crc(bit)
        self.drawing = [pair(self.cfg, 4*letter+i) for i in (0, 2)]
        self.pos = self.length
        self.drive()

    def drive(self):
        self.pos -= 1
        self.level = [x >> (2*self.pos) & 3 for x in self.drawing]
        self.waiting = 3 in self.level
        self.check_at = self.clock + WAIT_INPUT_GUARD + 1

    def report(self, bad, letter):
        self.last = letter
        self.pending.append((self.clock + RESULT_DELAY, Result(self.received, bad, letter, self.count)))
        self.cmd = None
        self.listening = False
        if bad:
            self.queue = None
            self.locked = False
            self.echoes.clear()
            self.waiting = False

    def judge(self, distance, letter, final=False):
        self.wear = max(self.wear, distance)
        self.last = letter
        before, self.prev = self.prev, letter
        row = self.cfg[32+self.rx]
        take = row >> 14 & 1
        bit = int(letter != row & 7)
        invalid = bit and (not take or letter != row >> 7 & 7)
        if distance > (self.cfg[49] >> 4 & 15) or (not self.raw and invalid):
            # a letter that is already on the wires is said to its end, and nobody judges it
            waiting, self.tail = self.waiting, self.op < 2 and self.pos >= 0
            self.report(True, letter)
            self.waiting = waiting and self.tail
            return
        if not self.raw:
            self.rx = row >> (3 + 7*bit) & 15
            if take:
                if self.cfg[49] & 8192:
                    self.received = (self.received << 1 & LONG) | bit
                else:
                    self.received = self.received >> 1 | bit << 31
                self.count += 1
                if not self.echo and self.cmd & 32:
                    self.step_crc(bit)
        if self.echo:
            done = final
        elif self.sync:
            done = before == (self.cmd >> 9 & 7) and letter == (self.cmd & 7)
        else:
            self.left -= 1 if self.raw else take
            done = not self.left
        if done:
            self.report(False, letter)

    def listen(self):
        track = self.cfg[49] & 256
        if self.op == 3:
            d, i = self.nearest()
            hit = d <= (self.cmd & 15) and self.cmd >> (4+i) & 1
            if track:
                if self.fresh:
                    # the letter may have ended on the last tick before the command
                    e, j = self.nearest(self.before) if isinstance(self.before, list) else self.before
                    self.hunt = (e, j) if e <= (self.cmd & 15) and self.cmd >> (4+j) & 1 else None
                self.fresh = False
                old, self.hunt = self.hunt, (d, i) if hit else None
                if old is None or old[0] > d:
                    return
                i = old[1]
            elif not hit:
                return
            self.prev = i
            self.age = int(bool(track))
            self.wear, self.rx, self.votes = 0, self.tx, 0
            self.locked = True
            self.cmd = None
            self.listening = False
            # one tick after the lock is already a candidate only for letters of two ticks
            self.candidates = [(1, self.nearest())] if track and self.length == 2 else []
            return
        self.age += 1
        n = self.length
        if not track:
            if self.age >= n:
                self.age = 0
                self.judge(*self.nearest())
            return
        if self.age >= n-1:
            self.candidates.append((self.age, self.nearest()))
        if self.age >= n+1:
            at, best = min(self.candidates, key=lambda a: (a[1][0], abs(a[0]-n), a[0]))
            calm = self.cfg[58] >> 8 & 15
            if calm:
                vote = at - n
                if vote:
                    self.votes += vote
                else:
                    self.votes -= (self.votes > 0) - (self.votes < 0)
                if not self.raw:
                    best = dict(self.candidates)[n]
                at = n
                if abs(self.votes) >= calm:
                    at += 1 if self.votes > 0 else -1
                    self.votes = 0
            self.age -= at
            self.candidates = [(t-at, x) for t, x in self.candidates if t > at and t-at >= n-1]
            self.judge(*best)

    def sample(self, inputs):
        self.before, self.judged = self.judged or self.window.copy(), None     # worked out only if needed
        for j in (0, 1):
            p = self.cfg[50] >> (8+4*j) & 15
            self.window[j] = (self.window[j] << 1 & WORD) | pin(inputs, p)

    def advance(self, inputs, previous, held):
        self.clock += 1
        cfg = self.cfg
        aux = cfg[53]
        tick_pin, break_pin = aux & 15, aux >> 10 & 15
        now, before = pin(inputs, tick_pin), pin(previous, tick_pin)
        b, old = pin(inputs, break_pin), pin(previous, break_pin)
        if held:
            self.abort()
            return
        if aux & 16384 and b != old and (now and before if aux & 32768 else b):
            listening = self.listening
            self.abort()
            self.brk = True
            if listening:
                self.report(True, 7)
        else:
            source = cfg[49] >> 11 & 3
            if self.waiting:
                if self.clock >= self.check_at and all(code != 3 or pin(inputs, cfg[50] >> (4*j) & 15)
                       for j, code in enumerate(self.level)):
                    self.waiting = False
                    self.phase = 0
                tick = False
            elif source:
                tick = now != before and (source == 3 or now == (source == 1))
            else:
                self.phase += cfg[48] or 65536
                tick = self.phase >= 65536
                self.phase &= WORD
            continuous = False
            if tick:
                if self.cmd is None or not self.echo:
                    self.sample(inputs)
                if self.cmd is not None:
                    if self.op >= 2:
                        self.listen()
                    elif self.pos >= 0:
                        if self.echo:
                            lag = 0 if source else max(0, (aux >> 4 & 15) - CHIP_DELAY)
                            self.echoes.append((self.clock + lag, self.pos == 0, not self.unsaid))
                        if self.pos:
                            self.drive()
                        elif self.unsaid:
                            self.send_letter()
                        else:
                            self.pos = -1
                            if not self.echo:
                                self.cmd = None
                                continuous = True
                                # the chip counts a said letter until its echo would be here, heard or not
                                self.owed = self.clock + (0 if source else aux >> 4 & 15) + SAID_DELAY
                elif self.tail:
                    if self.pos:
                        self.drive()
                    else:
                        self.pos, self.tail = -1, False
            while self.echoes and self.echoes[0][0] <= self.clock:
                _, end, final = self.echoes.popleft()
                self.sample(inputs)
                if end:
                    self.judge(*self.nearest(), final)
            self.start(continuous)
        while self.pending and self.pending[0][0] <= self.clock:
            self.result = self.pending.popleft()[1]


class Thread:
    def __init__(self):
        self.r = [0]*4
        self.inbox = self.outbox = None
        self.start = self.ret = self.mark = 0
        self.voice = Voice()
        self.stop()

    def stop(self):
        self.pc = self.start
        self.running = self.halted = self.watch = self.held = False
        self.zero = self.negative = self.bad = self.voice.brk = False
        self.last = self.count = 0
        self.voice.abort()

    def passed(self, now):
        return (now - self.mark) & WORD < 32768

    def execute(self, m):
        v, r = self.voice, self.r
        w = m.program[self.pc]
        op, d, s = w >> 12, w >> 10 & 3, w >> 8 & 3
        a, b = r[d], r[s]
        lo, k, sub = w & 255, w & 15, w >> 8 & 15
        pc = self.pc + 1
        dest = self.pc + signed(lo)
        if op < 4:
            if v.queue is not None:
                return
            if not self.held:
                v.queue = w
                v.ready = v.clock + 1 + (QUEUE_DELAY if op < 2 else HEAR_DELAY)
        elif op == 4:
            ok = v.crc == pair(v.cfg, 54)
            if (True, self.zero, not self.zero, self.bad, not self.bad, ok, not ok,
                self.inbox is not None, self.outbox is None, self.negative, v.brk,
                v.busy, *m.signals)[sub]:
                pc = dest
        elif op == 5:
            if (self.last == sub & 7) != bool(sub & 8):
                pc = dest
        elif op == 6:
            r[d] = (lo, a & 255 | lo << 8, (a + signed(lo)) & WORD,
                    (a + signed(lo)) & WORD)[s]
            self.zero = s >= 2 and not r[d]
        elif op == 7:
            fn = lo >> 4
            x = (b, a+b, a-b, a&b, a|b, a^b, a << k, a >> k, a+signed(k, 8),
                 a-b, b << 8 | b >> 8, ~b)[fn] & WORD
            if fn != 9:
                r[d] = x
            self.zero, self.negative = x == 0, bool(x & 32768)
        elif op in (8, 9):
            addr = (b + (lo & 63)) & 1023
            if op == 9:
                m.data[addr] = a
            if lo & 128:
                r[s] = b+1 & WORD
            if op == 8:
                r[d] = m.data[addr]
            m.data_used = True
        elif op == 10:
            fn = w >> 6 & 15
            res = v.result
            if fn < 2:
                if self.held:
                    res = Result(0, True, 7, 0)
                if res is None:
                    return
                r[d] = res.data >> (16*fn) & WORD
                self.bad, self.last, self.count = res.bad, res.letter, res.count
                if lo & 32:
                    v.result = None
            elif fn < 4:
                if v.queue is not None:
                    return
                shift = 16*(fn-2)
                v.buffer = (v.buffer & ~(WORD << shift)) | a << shift
            elif fn == 4:
                if self.inbox is None:
                    return
                r[d], self.inbox = self.inbox, None
            elif fn == 5:
                if self.outbox is not None:
                    return
                self.outbox = a
            elif fn == 6:
                r[d] = (self.bad << 15 | bool(res and res.bad) << 14 |
                        (res is not None) << 13 | v.busy << 12 | self.count << 6 | self.last)
            else:
                r[d] = (m.inputs, m.now, v.wear, v.crc & WORD, v.crc >> 16)[fn-7]
        elif op == 11:
            expired = self.passed(m.now)
            timeout = expired and w & 512
            if d == 0:
                if not timeout and pin(m.inputs, k) != s & 1:
                    return
            elif d == 1:
                if not expired:
                    return
            elif d == 2:
                if not m.signals[k & 3]:
                    return
                m.signals[k & 3] = False
            elif s & 1:
                if not (v.brk or timeout):
                    return
                v.brk = False
            elif v.busy:
                return
        elif op == 12:
            r[d] = a-1 & WORD
            if a != 1:
                pc = dest
        elif op == 13:
            v.configure(b & 63 if w & 8 else w >> 4 & 63, a)
        elif op == 14:
            if d < 2:
                if d:
                    self.ret = pc & 511
                pc = w & 511
            elif d == 2:
                pc = self.ret
            else:
                self.mark = ((self.mark if s & 2 else m.now) + r[k & 3]) & WORD
                self.watch = bool(s & 1)
                self.held = self.watch and self.passed(m.now)
        elif sub == 0:
            self.halted = True
        elif sub == 1:
            v.crc = 0 if lo & 32 else LONG << (31-(lo & 31)) & LONG
        elif sub == 2:
            v.tx = v.rx = k
        elif sub == 3:
            v.abort()
        elif sub == 4:
            m.signals[k & 3] = True
        elif sub == 5 and k < 14:
            m.manual[k] = (lo >> 4 & 1) if lo & 32 else 2
        self.pc = pc & 511


class Letterpress:
    def __init__(self):
        self.program = [0]*512
        self.data = [0]*1024
        self.threads = [Thread() for _ in range(4)]
        self.manual = [2]*14
        self.signals = [False]*4
        self.clocks = self.mask = self.errors = 0
        self.inputs = self.levels = HIGH
        self.driven = 0
        self.pipe = deque([HIGH]*INPUT_DELAY)
        self.spi_pipe = deque([4]*SPI_INPUT_DELAY)
        self.data_used = False
        self.host_request = None
        self.spi_clock = self.miso = 0
        self.select = 1

    @property
    def now(self):
        return self.clocks >> 4 & WORD

    @property
    def irq(self):
        return bool(self.mask & (self.read(3, 1) >> 8))

    def run(self, bits):
        for i, t in enumerate(self.threads):
            if bits >> i & 1:
                t.running = True
            else:
                t.stop()

    def read(self, space, addr):
        if space == 0:
            if all(t.running and not t.halted for t in self.threads):
                self.errors |= 1
                return 0
            return self.program[addr & 511]
        if space == 1:
            return self.data[addr & 1023]
        if space == 2:
            t = self.threads[addr & 3]
            x, t.outbox = t.outbox, None
            return x or 0
        if addr == 0:
            return sum(t.running << i for i,t in enumerate(self.threads))
        if addr == 1:
            return sum((t.halted << 12 | (t.outbox is not None) << 8 |
                        (t.inbox is not None) << 4 | t.voice.busy) << i
                       for i,t in enumerate(self.threads))
        if addr < 4:
            return (self.mask, self.errors)[addr-2]
        if addr < 8:
            return self.threads[addr-4].start
        if addr < 12:
            v = self.threads[addr-8].voice
            return v.last << 8 | v.wear
        return 0x4c50 if addr == 12 else 0

    def write(self, space, addr, x):
        x &= WORD
        if space == 0:
            if all(t.running and not t.halted for t in self.threads):
                self.errors |= 1
            else:
                self.program[addr & 511] = x
        elif space == 1:
            self.data[addr & 1023] = x
        elif space == 2:
            t = self.threads[addr & 3]
            if t.inbox is None:
                t.inbox = x
            else:
                self.errors |= 2
        elif addr == 0:
            if x & 16:
                self.manual = [2]*14
                self.signals = [False]*4
                for t in self.threads:
                    t.voice = Voice()
                    t.inbox = t.outbox = None
                    t.stop()
            self.run(x)
        elif addr == 2:
            self.mask = x & 255
        elif addr == 3:
            self.errors &= ~x
        elif 4 <= addr < 8:
            t = self.threads[addr-4]
            t.start = x & 511
            if not t.running:
                t.pc = t.start

    def spi(self, ui):
        clk, bit, cs = ui & 1, ui >> 1 & 1, ui >> 2 & 1
        if cs:
            self.miso = 0
        else:
            if self.select:
                self.bits = self.shift = self.reply = 0
                self.header = self.pop_box = None
            if clk and not self.spi_clock:
                self.shift = self.shift << 1 | bit
                self.bits += 1
                if self.bits == 16:
                    if self.header is None:
                        self.header = self.shift
                        self.addr = self.header & 4095
                    else:
                        space = self.header >> 14
                        if self.pop_box is not None:
                            self.threads[self.pop_box].outbox = None
                            self.pop_box = None
                        if space == 1:
                            if self.host_request is not None:
                                self.errors |= 1
                            self.host_request = (self.addr & 1023, None if self.header & 8192 else self.shift)
                        elif self.header & 8192:
                            if space == 2:
                                box = self.threads[self.addr & 3].outbox
                                self.reply = box or 0
                                if box is not None:
                                    self.pop_box = self.addr & 3
                            else:
                                self.reply = self.read(space, self.addr)
                        else:
                            self.write(space, self.addr, self.shift)
                        if space != 2:
                            self.addr = self.addr + 1 & 4095
                    self.bits = self.shift = 0
            if not clk and self.spi_clock:
                self.miso = self.reply >> (15-self.bits) & 1
        self.select, self.spi_clock = cs, clk

    def outputs(self):
        codes = self.manual.copy()
        for t in self.threads:
            v = t.voice
            for j, code in enumerate(v.level):
                p = v.cfg[50] >> (4*j) & 15
                if p < 14:
                    codes[p] = 2 if code == 1 and v.cfg[49] >> (9+j) & 1 else code
        levels, driven = HIGH, 0
        for p, code in enumerate(codes):
            if code < 2:
                driven |= 1 << p
                if not code:
                    levels ^= 1 << p
        self.levels, self.driven = levels, driven
        return levels, driven

    def step(self, pins=HIGH, ui=4):
        previous = self.inputs
        self.pipe.append(pins & 8191 | 8192)
        self.inputs = self.pipe.popleft()
        self.data_used = False
        slot = (FIRST_SLOT + self.clocks) & 3
        for i,t in enumerate(self.threads):
            if t.watch and t.passed(self.now):
                t.held = True
                t.voice.abort()
            if i == slot and t.running and not t.halted:
                t.execute(self)
            t.voice.advance(self.inputs, previous, t.held)
        self.spi_pipe.append(ui)
        ui = self.spi_pipe.popleft()
        if ui != 4 or not self.select:
            self.spi(ui)
        if self.host_request is not None and not self.data_used:
            addr, value = self.host_request
            if value is None:
                self.reply = self.data[addr]
            else:
                self.data[addr] = value
            self.host_request = None
        self.clocks += 1
        return self.outputs()

