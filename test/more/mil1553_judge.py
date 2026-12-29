# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""MIL-STD-1553B on two wires, P and N. Times are in ps. (1, 0) is positive, (0, 1) negative, both equal is silence.

read(p, n)               what the chip sent on each wire, [(ps, level), ...]: a list of messages, each a list of Words
wave(words)              a right signal of one message, a trace for P and one for N. off, shake: errors of the far end
command(rt, transmit, sub, count), status(rt, ...), data(value)     words for wave and for the devices
check_response(last, first), check_gap(last, first)                 the times between two messages
RemoteTerminal(...)      the far end of a bus controller. BusController(messages): the far end of a remote terminal
                         step(ps, (p, n) of the chip) gives (p, n) or None. Call it at every change of the chip and
                         when `due` (ps) comes. errors tells in words what the chip did wrong
Outside the chip: a 1553 transceiver with its transformer. It needs P and N, and gives P and N back.

Source: MIL-STD-1553B, 21 September 1978, public. "4.3.3.3" is a paragraph of it.
Not covered: transfers from one remote terminal to another, two buses, the voltages. A pause of up to 25 ns with
both wires equal between the halves of a bit counts as one crossing in its middle (our reading, for slow switches).
"""

import random
import sys
from collections import namedtuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from standards import Wrong, need  # noqa: E402

US = 1_000_000
HALF = 500_000                          # half a bit at 1 Mb/s, 4.3.3.3
RATE = 0.001                            # 0.1 percent, 4.3.3.3
EDGE_TX = 25_000                        # from one crossing to the next, 4.5.2.1.1.2 and 4.5.2.2.1.2
EDGE_RX = 150_000                       # the same where it arrives, 4.5.2.1.2.1 and 4.5.2.2.2.1
RESPONSE = (4 * US, 12 * US)            # 4.3.3.8, from the middle of the parity bit to the middle of the sync
GAP = 4 * US                            # 4.3.3.7, at least, measured the same way
TIMEOUT = 14 * US                       # 4.3.3.9, at least
ROUND = 1_000                           # 1 ns, for times that were rounded on the way
LONGEST = 800 * US                      # 4.4.1.3
SYNC = {"command": [1] * 3 + [-1] * 3, "data": [-1] * 3 + [1] * 3}        # 4.3.3.5.1.1 and 4.3.3.5.2.1
BROADCAST = 31                          # 4.3.3.5.1.2
MODE = (0, 31)                          # subaddresses that mean a mode code, 4.3.3.5.1.7
SYNCHRONIZE, SEND_STATUS, SEND_VECTOR, SYNCHRONIZE_DATA, SEND_COMMAND = 1, 2, 16, 17, 18       # table I


class Word(namedtuple("Word", "kind value sync parity", defaults=(None, None))):
    """kind "command" (a status word looks the same) or "data", and 16 bits. For a word that was read, sync is
    the time of the crossing in the middle of its sync and parity the one in the middle of its last bit."""

    rt = property(lambda self: self.value >> 11)
    transmit = property(lambda self: self.value >> 10 & 1)
    sub = property(lambda self: self.value >> 5 & 31)
    code = property(lambda self: self.value & 31)
    count = property(lambda self: self.value & 31 or 32)   # 4.3.3.5.1.5
    is_mode = property(lambda self: self.sub in MODE)

    def same(self, other):
        return self[:2] == other[:2]


def command(rt, transmit, sub, count):
    """4.3.3.5.1. count is 1 to 32 words, or the mode code if the subaddress is 0 or 31."""
    return Word("command", rt << 11 | transmit << 10 | sub << 5 | count & 31)


def status(rt, error=0, request=0, broadcast=0, busy=0, subsystem=0, bus=0, flag=0):
    """4.3.3.5.3. The instrumentation bit and the three reserved bits are zero."""
    return Word("command", rt << 11 | error << 10 | request << 8 | broadcast << 4 | busy << 3 | subsystem << 2 | bus << 1 | flag)


def data(value):
    return Word("data", value)


def halves(word, spoil=None):
    """The 40 halves of a word. The last bit makes the number of ones odd, 4.3.3.5.1.6."""
    bits = [word.value >> k & 1 for k in range(15, -1, -1)]
    bits.append(1 - sum(bits) % 2 ^ (spoil == "parity"))
    out = list(SYNC[word.kind])
    if spoil == "sync":
        out = [1, 1, 1, 1, -1, -1]
    for b in bits:
        out += [1, -1] if b else [-1, 1]                   # 4.3.3.2
    if spoil == "code":
        out[21] = out[20]                                  # a bit without a crossing in its middle
    return out[:-2] if spoil == "short" else out


# ---- Speaking ----------------------------------------------------------------------------------

def signal(words, start=0, off=0.0, shake=0, rng=None, spoil=None):
    """[(ps, sign), ...] of one message, sign 1, -1 or 0. spoil = (number of the word, "parity", "sync", "code" or "short")."""
    rng = rng or random.Random(0)
    levels = [s for k, w in enumerate(words) for s in halves(w, spoil[1] if spoil and spoil[0] == k else None)]
    half, out, last = HALF / (1 + off), [], 0
    for k, sign in enumerate([*levels, 0]):
        if sign != last:
            out.append((round(start + k * half + (rng.uniform(-shake, shake) if 0 < k < len(levels) else 0)), sign))
            last = sign
    return out


def wires(signs, rest=0):
    """Two traces from [(ps, sign), ...]. rest: the level of both wires in silence, some transceivers have 1."""
    pair = {1: (1, 0), -1: (0, 1), 0: (rest, rest)}
    out = ([], [])
    for ps, sign in signs:
        for trace, level in zip(out, pair[sign]):
            if not trace or trace[-1][1] != level:
                trace.append((ps, level))
    return out


def wave(words, off=0.0, shake=0, lead=20 * US, rng=None, rest=0, spoil=None, beyond=False):
    """One message after `lead` of silence. off: the clock is so much faster, up to 0.001. shake: every crossing
    moves by up to so many ps. 12500 is a transmitter at its limit, 75000 the worst that a receiver has to take."""
    if not beyond and not (abs(off) <= RATE and 0 <= shake <= EDGE_RX / 2):
        raise ValueError("outside of the standard")
    return wires([(0, 0), *signal(words, lead, off, shake, rng, spoil)], rest)


# ---- Reading -----------------------------------------------------------------------------------

def join(p, n):
    """One trace of signs from the traces of the two wires. A short pause inside a word becomes one crossing."""
    changes = sorted({ps for ps, _ in p} | {ps for ps, _ in n})
    changes = [ps for ps in changes if ps >= max(p[0][0], n[0][0])]
    out, i, k = [], 0, 0
    for ps in changes:
        while i + 1 < len(p) and p[i + 1][0] <= ps:
            i += 1
        while k + 1 < len(n) and n[k + 1][0] <= ps:
            k += 1
        sign = p[i][1] - n[k][1]
        if not out or out[-1][1] != sign:
            out.append((ps, sign))
    k = 1
    while k + 1 < len(out):
        before, pause, after = out[k - 1], out[k], out[k + 1]
        if pause[1] == 0 and before[1] == -after[1] != 0 and after[0] - pause[0] <= EDGE_TX:
            out[k : k + 2] = [((pause[0] + after[0]) // 2, after[1])]
        k += 1
    return out


def message_of(signs, edge=EDGE_TX):
    """The words of one message, from [(ps, sign), ...] that begins with its first level and ends with silence."""
    need(signs[-1][1] == 0, "the message does not end")
    levels, start = [], signs[0][0]
    times = []                                             # the crossing at the start of each half, if there is one
    for (t0, sign), (t1, _) in zip(signs, signs[1:]):
        count = round((t1 - t0) / HALF)
        need(1 <= count <= 4 and abs(t1 - t0 - count * HALF) <= edge + RATE * count * HALF + ROUND,
             f"{(t1 - t0) / US:.3f} us from one crossing to the next, at {(t0 - start) / US:.1f} us")
        levels += [sign] * count
        times += [t0] + [None] * (count - 1)
    length = signs[-1][0] - start
    need(abs(length - len(levels) * HALF) <= RATE * len(levels) * HALF + 2 * edge, "the bit rate is more than 0.1 % off")
    need(length <= LONGEST, f"a transmission of {length / US:.0f} us, 800 is the longest")
    need(len(levels) % 40 == 0, f"{len(levels) / 2} bit times are not whole words of 20")
    words = []
    for k in range(0, len(levels), 40):
        now = levels[k : k + 40]
        kinds = [kind for kind, sync in SYNC.items() if sync == now[:6]]
        need(kinds, f"word {len(words)} has no valid sync")
        bits = []
        for i in range(6, 40, 2):
            need(now[i] == -now[i + 1], f"bit {i // 2 + 1} of word {len(words)} has no crossing in its middle")
            bits.append(int(now[i] == 1))
        need(sum(bits) % 2 == 1, f"word {len(words)} has even parity")
        value = sum(b << 15 - i for i, b in enumerate(bits[:16]))
        words.append(Word(kinds[0], value, times[k + 3], times[k + 39]))
    return words


def first_word(signs):
    """The first word of a message that is damaged further on, or None if that word is damaged too."""
    end = signs[0][0] + 40 * HALF
    part = [(ps, sign) for ps, sign in signs if ps < end - HALF / 2]
    try:
        return message_of([*part, (end, 0)])[0]
    except Wrong:
        return None


def cut(signs):
    """The parts between two silences."""
    parts, now = [], []
    for ps, sign in signs:
        if sign or now:
            now.append((ps, sign))
        if not sign and now:
            parts.append(now)
            now = []
    return parts + [now] if now else parts


def read(p, n, edge=EDGE_TX):
    """Every message in the traces of the two wires. A message goes on as long as there is no silence in it."""
    return [message_of(part, edge) for part in cut(join(p, n))]


def check_response(last, first):
    """The time of a remote terminal between the last word it heard and its status word. Gives it in ps."""
    t = first.sync - last.parity
    need(RESPONSE[0] - ROUND <= t <= RESPONSE[1] + ROUND, f"a response after {t / US:.2f} us, 4 to 12 are allowed")
    return t


def check_gap(last, first):
    """The time that a bus controller leaves between two messages. Gives it in ps."""
    t = first.sync - last.parity
    need(t >= GAP - ROUND, f"a gap of {t / US:.2f} us between messages, at least 4 are asked")
    return t


def data_words_after(first):
    """How many data words follow a command and how many follow its status: (from the controller, from the terminal)."""
    count = first.count if not first.is_mode else int(first.code >= 16)
    return (0, count) if first.transmit else (count, 0)


def check_answer(asked, answer):
    """The message of a remote terminal against the message that asked for it. Gives (status word, data values)."""
    first = asked[0]
    need(first.rt != BROADCAST, "nobody answers a broadcast, 4.3.3.6.7")
    need(answer[0].kind == "command", "a response begins with a status word")
    need(answer[0].rt == first.rt, f"terminal {answer[0].rt} answers for {first.rt}")
    need(answer[0].value & 0x02E0 == 0, "a reserved bit or the instrumentation bit of the status word is one")
    need(all(w.kind == "data" for w in answer[1:]), "a command sync inside a response")
    if asked[-1].parity is not None:
        check_response(asked[-1], answer[0])
    refused = answer[0].value >> 10 & 1 or answer[0].value >> 3 & 1            # message error or busy
    want = 0 if refused and len(answer) == 1 else data_words_after(first)[1]
    need(len(answer) - 1 == want, f"{len(answer) - 1} data words, {want} were asked")
    return answer[0], [w.value for w in answer[1:]]


# ---- The far end -------------------------------------------------------------------------------

class Side:
    """What both devices share: they hear one message at a time and play one."""

    def __init__(self, off, shake, rng):
        self.off, self.shake, self.rng, self.errors = off, shake, rng or random.Random(0), []
        self.sign, self.trace, self.since, self.plan, self.out, self.ends = 0, [], 0, [], None, None

    def hear(self, ps, levels):
        """Gives a finished message of the chip, or None. Of a wrong one its first word, or a text."""
        p, n = levels if levels is not None else (0, 0)
        sign = p - n
        if sign != self.sign:
            if self.out is not None and sign:
                self.errors.append(f"{ps}: both ends talk at once")
            if sign or self.trace:
                self.trace.append((ps, sign))
            self.sign, self.since = sign, ps
        if self.trace and not self.sign and ps - self.since >= HALF:
            signs, self.trace = self.trace, []
            try:
                return message_of(join([(t, int(s > 0)) for t, s in signs], [(t, int(s < 0)) for t, s in signs]))
            except Wrong as wrong:
                self.errors.append(f"{signs[0][0]}: {wrong}")
                return first_word(signs) or str(wrong)
        return None

    def say(self, words, sync, spoil=None):
        """Plays a message so that the middle of its first sync is at `sync`. Gives the words with their times."""
        made = signal(words, 0, self.off, self.shake, self.rng, spoil)
        self.plan = [(round(sync) - made[1][0] + ps, sign) for ps, sign in made]
        self.ends = self.plan[-2][0]                       # the crossing in the middle of the last bit

    def play(self, ps):
        while self.plan and self.plan[0][0] <= ps:
            sign = self.plan.pop(0)[1]
            self.out = {1: (1, 0), -1: (0, 1), 0: None}[sign]
        return self.out

    def times(self):
        out = [self.plan[0][0]] if self.plan else []
        return out + [self.since + HALF] if self.trace and not self.sign else out


class RemoteTerminal(Side):
    """A remote terminal with 32 words in each subaddress, 4.4.3.

    memory: {subaddress: [32 values]} for both directions. wait: its response time in ps, 4 to 12 us.
    silent: so many commands get no answer. spoil: so many answers have a wrong parity in their last word.
    busy: it answers with the busy bit and no data. heard: every good message that was for it."""

    def __init__(self, rt, memory=None, wait=8 * US, off=0.0, shake=0, rng=None, silent=0, spoil=0, busy=False, vector=0):
        super().__init__(off, shake, rng)
        if not RESPONSE[0] <= wait <= RESPONSE[1]:
            raise ValueError("a response takes 4 to 12 us")
        self.rt, self.wait, self.silent, self.spoil, self.busy, self.vector = rt, wait, silent, spoil, busy, vector
        self.memory = {sub: list((memory or {}).get(sub, [0] * 32)) for sub in range(1, 31)}
        self.heard, self.error, self.broadcast, self.last, self.before = [], 0, 0, 0, None

    @property
    def due(self):
        return min(self.times(), default=None)

    def step(self, ps, levels):
        got = self.hear(ps, levels)
        if isinstance(got, list):
            self.obey(got)
        elif got is not None:
            self.before = None
            if isinstance(got, Word) and got.kind == "command" and got.rt in (self.rt, BROADCAST) and not got.transmit:
                self.error = 1                             # 4.4.3.6: a good receive command with bad data words
                self.broadcast = int(got.rt == BROADCAST)
        return self.play(ps)

    def obey(self, words):
        first = words[0]
        if self.before is not None:
            try:
                check_gap(self.before, first)
            except Wrong as wrong:
                self.errors.append(f"{first.sync}: {wrong}")
        self.before = words[-1]
        if first.kind != "command":
            self.errors.append(f"{first.sync}: a message must begin with a command word")
            return
        if first.rt not in (self.rt, BROADCAST):
            return
        everybody = first.rt == BROADCAST
        keeps = first.is_mode and first.transmit and first.code in (SEND_STATUS, SEND_COMMAND) and not everybody
        if not keeps:                                      # 4.3.3.5.4: a new command clears the status
            self.error = self.broadcast = 0
        want = data_words_after(first)[0]
        if len(words) - 1 != want or any(w.kind != "data" for w in words[1:]):
            self.errors.append(f"{first.sync}: {len(words) - 1} data words after a command that asks for {want}")
            self.error = 1                                 # 4.4.3.6: no status word now, but the bit is kept
            return
        self.heard.append(words)
        self.broadcast = max(self.broadcast, int(everybody))
        reply, answer = [], True
        if first.is_mode:
            if first.transmit and first.code == SEND_VECTOR:
                reply = [data(self.vector)]
            elif first.transmit and first.code == SEND_COMMAND:
                reply = [data(self.last)]
            elif not (first.transmit and first.code in (SYNCHRONIZE, SEND_STATUS) or not first.transmit and first.code == SYNCHRONIZE_DATA):
                self.error = 1                             # 4.4.3.4: a mode code that this terminal does not have
        elif first.transmit:
            reply = [data(v) for v in self.memory[first.sub][: first.count]]
        elif not self.busy:
            self.memory[first.sub][: first.count] = [w.value for w in words[1:]]
        if not (first.is_mode and first.code == SEND_COMMAND):
            self.last = first.value
        if everybody:
            answer = False
        if self.silent and answer:
            self.silent, answer = self.silent - 1, False
        if not answer:
            return
        if self.busy or self.error and not keeps:
            reply = []
        out = [status(self.rt, error=self.error, broadcast=self.broadcast, busy=int(self.busy)), *reply]
        spoil, self.spoil = ((len(out) - 1, "parity") if self.spoil else None), max(0, self.spoil - 1)
        self.say(out, words[-1].parity + self.wait, spoil)
        self.before = self.before._replace(parity=self.ends)


class BusController(Side):
    """Sends a list of messages to the chip, one after the other, and judges every response.

    messages: lists of Words, or (list, spoil) with a spoil of signal(). gap: ps between messages, at least 4 us.
    results has one entry for each: (status word, data values), or None if nobody answered within 14 us.
    A silence is right after a broadcast, after a damaged message and for another address. The test decides."""

    def __init__(self, messages, gap=20 * US, off=0.0, shake=0, rng=None, start=50 * US):
        super().__init__(off, shake, rng)
        if gap < GAP:
            raise ValueError("4 us between messages at least")
        self.messages = [m if isinstance(m, tuple) else (m, None) for m in messages]
        self.gap, self.next, self.asked, self.results, self.waits = gap, start, None, [], []

    @property
    def done(self):
        return not self.messages and self.asked is None and not self.plan

    @property
    def due(self):
        times = self.times()
        if not self.plan and not self.trace:
            if self.asked:
                times.append(self.asked[-1].parity + TIMEOUT + US)
            elif self.messages:
                times.append(self.next - 3 * HALF - HALF)
        return min(times, default=None)

    def step(self, ps, levels):
        got = self.hear(ps, levels)
        if got is not None and self.asked is None:
            self.errors.append(f"{ps}: the chip talks without being asked")
        elif got is not None:
            result = None
            if isinstance(got, list):
                try:
                    result = check_answer(self.asked, got)
                    self.waits.append(got[0].sync - self.asked[-1].parity)
                except Wrong as wrong:
                    self.errors.append(f"{got[0].sync}: {wrong}")
            self.finish(result, got[-1].parity if isinstance(got, list) else self.since)
        elif self.asked and not self.plan and not self.trace and ps > self.asked[-1].parity + TIMEOUT:
            self.finish(None, ps)
        if self.messages and self.asked is None and not self.plan and not self.trace and ps >= self.next - 4 * HALF:
            words, spoil = self.messages.pop(0)
            self.say(words, max(self.next, ps + 3 * HALF + HALF), spoil)
            self.asked = [*words[:-1], words[-1]._replace(parity=self.ends)]
        return self.play(ps)

    def finish(self, result, ps):
        self.results.append(result)
        self.asked, self.next = None, ps + self.gap
