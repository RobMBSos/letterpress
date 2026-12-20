#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The eight memories of tools/taught.py on the model, with a controller that moves the two wires.

One step is one clock. The controller keeps the shortest times that the I2C standard allows at
400 kHz. Every answer is compared with eight memories written here from the data sheet.

    python3 model/memories.py [seeds]       random conversations
    python3 model/memories.py damage        the same conversation with one bit of the program wrong,
                                            for every bit: how many of these the test catches
"""
import random
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import programs as p
import taught as t
from asm import assemble
from letterpress import HIGH, Letterpress

SCL, SDA = 2, 3
BASE = 64                               # where the alphabet is in the data memory
LOW, HOLD, FREE = 78, 37, 79            # clocks: 1.3 us, 0.6 us and 1.3 us at 60 MHz, rounded up
SLOW_HOLD = 240                         # 4 us: the start of a slow controller


class Controller:
    def __init__(self, chip, rng):
        self.chip, self.rng, self.low, self.clock, self.fall, self.starts = chip, rng, 0, 0, 0, 0
        self.others = False              # True while the talk is not for the chip: it must leave the wires alone

    def step(self, clocks=1):
        for _ in range(clocks):
            assert not (self.others and self.chip.driven & (1 << SCL | 1 << SDA)), "the chip pulls a wire while others talk"
            self.chip.step(self.chip.levels & ~self.low & HIGH)
            self.clock += 1

    def set(self, wire, level):
        self.low = self.low & ~(1 << wire) if level else self.low | 1 << wire

    def level(self, wire):
        return (self.chip.levels & ~self.low) >> wire & 1

    def rise(self):
        """Lets the clock go and waits until it is high: a memory may hold it."""
        self.set(SCL, 1)
        self.step()
        for _ in range(5000):
            if self.level(SCL):
                return
            self.step()
        raise AssertionError("the clock is held for ever")

    def bit(self, value):
        self.step(self.rng.randrange(1, 48))
        self.set(SDA, value)
        self.step(max(1, self.fall + LOW - self.clock))
        self.rise()
        self.step(HOLD - 1)
        level = self.level(SDA)
        self.set(SCL, 0)
        self.step()
        self.fall = self.clock
        return level

    def start(self, again=False):
        if again:
            self.step(24)
            self.set(SDA, 1)
            self.step(60)
            self.rise()
            self.step(HOLD)
        self.set(SDA, 0)
        self.starts += 1
        self.step(HOLD if self.starts % 2 else SLOW_HOLD)      # every other start is a slow one: the program must wait for the clock
        self.set(SCL, 0)
        self.step()
        self.fall = self.clock

    def stop(self):
        self.step(18)
        self.set(SDA, 0)
        self.step(66)
        self.rise()
        self.step(HOLD)
        self.set(SDA, 1)
        self.step(FREE)

    def send(self, value, answer=1):
        """One byte. True if it was acknowledged. With answer 0 the controller plays a device that acknowledges."""
        for k in range(7, -1, -1):
            self.bit(value >> k & 1)
        return not self.bit(answer)

    def take(self, last):
        """One byte from a memory. `last` is the answer to it: 0 for more, 1 for no more, None for no answer at all."""
        value = 0
        for _ in range(8):
            value = value << 1 | self.bit(1)
        if last is not None:
            self.bit(last)
        return value


class Memory:
    """A 24C01 as its data sheet has it: 128 bytes, pages of 8, one pointer."""

    def __init__(self, contents):
        self.bytes, self.at = bytearray(contents), 0

    def write(self, pointer, data):
        self.at = pointer % t.MEMORY
        for byte in data:
            self.bytes[self.at] = byte
            self.at = self.at - self.at % t.PAGE + (self.at + 1) % t.PAGE

    def read(self, count):
        data = []
        for _ in range(count):
            data.append(self.bytes[self.at])
            self.at = (self.at + 1) % t.MEMORY
        return data


def program():
    """The loader and the program, and where the program begins."""
    loader, _ = assemble(p.LOADER)
    words, _ = assemble(p.LOADER + t.MEMORIES, names=dict(BASE=BASE, SCL=SCL, SDA=SDA))
    return words, len(loader)


KINDS = ["write", "read", "now", "call", "nobody", "others", "deaf", "cut address", "cut write", "cut read", "no answer"]


def conversation(seed, operations=40, damage=None):
    """Random talk with all eight memories. `damage` is (word, bit): that bit of the program is wrong."""
    rng = random.Random(seed)
    chip = Letterpress()
    words, begin = program()
    if damage:
        words[begin + damage[0]] ^= 1 << damage[1]
    contents = bytes(rng.randrange(256) for _ in range(8 * t.MEMORY))
    chip.data[:] = [rng.randrange(65536) for _ in chip.data]
    chip.data[BASE : BASE + 59] = t.memories(SCL, SDA)
    chip.data[BASE + 128 : BASE + 128 + 4 * t.MEMORY] = t.memory_words(contents)
    before = list(chip.data)
    chip.program[: len(words)] = words
    chip.write(3, 4, begin)
    chip.run(1)
    bus = Controller(chip, rng)
    bus.step(2000)
    model = [Memory(contents[t.MEMORY * d : t.MEMORY * (d + 1)]) for d in range(8)]

    def read(d, count, pointer=None):
        """Reads from memory d and compares. With a pointer it sets that first."""
        if pointer is not None:
            assert bus.send(0xA0 | d << 1) and bus.send(pointer), f"memory {d} did not take a pointer"
            model[d].write(pointer, [])
            bus.start(again=True)
        assert bus.send(0xA1 | d << 1), f"memory {d} did not answer to a read"
        got, want = [bus.take(k == count - 1) for k in range(count)], model[d].read(count)
        assert got == want, f"memory {d} gave {got}, in it is {want}"

    for n in range(operations):
        kind = KINDS[n] if n < len(KINDS) else rng.choice(KINDS)
        d, e = rng.sample(range(8), 2)
        pointer = rng.choice([rng.randrange(t.MEMORY), t.MEMORY - 1, rng.randrange(16) * t.PAGE + t.PAGE - 1, rng.randrange(256)])
        bus.start()
        if kind == "write":
            data = [rng.randrange(256) for _ in range(rng.choice([1, 1, 2, 3, 8, 9, rng.randrange(1, 12)]))]
            assert all([bus.send(0xA0 | d << 1), bus.send(pointer)] + [bus.send(byte) for byte in data]), f"memory {d} did not take a write"
            model[d].write(pointer, data)
        elif kind == "read":
            read(d, rng.randrange(1, 6), pointer)
        elif kind == "now":
            read(d, rng.randrange(1, 4))
        elif kind == "call":
            assert bus.send(0xA0 | d << 1), f"memory {d} did not answer"
        elif kind == "nobody":
            address = rng.choice([a for a in range(8, 120) if a >> 3 != 10])
            assert not bus.send(address << 1 | rng.randrange(2)), f"somebody answered to {address:02x}"
        elif kind == "others":
            # Another device is called and answers. Its bytes look like calls for a memory. The chip must stay silent.
            bus.others = True
            bus.send(rng.choice([a for a in range(8, 120) if a >> 3 != 10]) << 1 | rng.randrange(2), answer=0)
            for _ in range(rng.randrange(1, 5)):
                bus.send(rng.choice([0xA0 | rng.randrange(16), rng.randrange(256)]), answer=0)
            bus.others = False
            if rng.randrange(2):                                         # and then, without a stop, a memory
                bus.start(again=True)
                read(d, 2)
        elif kind == "deaf":
            # Nobody answers and the controller sends on all the same. Counted from the missing answer,
            # its bytes look like a call for a memory.
            bus.others = True
            bus.send(rng.choice([a for a in range(8, 120) if a >> 3 != 10]) << 1 | rng.randrange(2))
            for _ in range(rng.randrange(1, 4)):
                bus.send(0x40 | rng.randrange(32))
            bus.others = False
        elif kind == "cut address":
            # A new start in the middle of an address. The talk that follows is the one that counts.
            for k in range(rng.randrange(1, 8)):
                bus.bit((0xA1 | d << 1) >> 7 - k & 1)
            bus.start(again=True)
            read(e, 2, pointer)
        elif kind == "cut write":
            # A stop in the middle of a byte: the byte is not written.
            data = [rng.randrange(256) for _ in range(rng.randrange(1, 4))]
            assert all([bus.send(0xA0 | d << 1), bus.send(pointer)] + [bus.send(byte) for byte in data]), f"memory {d} did not take a write"
            for k in range(rng.randrange(1, 8)):
                bus.bit(rng.randrange(2))
            model[d].write(pointer, data)
        elif kind == "cut read":
            # A new start in the middle of a byte that is read. The wire must be high for that, so the byte is 255.
            assert all([bus.send(0xA0 | d << 1), bus.send(pointer), bus.send(255)]), f"memory {d} did not take a write"
            model[d].write(pointer, [255])
            bus.start(again=True)
            assert bus.send(0xA0 | d << 1) and bus.send(pointer), f"memory {d} did not take a pointer"
            bus.start(again=True)
            assert bus.send(0xA1 | d << 1), f"memory {d} did not answer to a read"
            for k in range(rng.randrange(1, 8)):
                assert bus.bit(1), f"memory {d} gave a zero in a byte that is 255"
            model[d].write(pointer, [])
            model[d].read(1)                                             # the pointer moved when the byte began
            bus.start(again=True)
            read(e, 1)
        else:
            # A stop where the answer to a byte is due.
            assert bus.send(0xA1 | d << 1), f"memory {d} did not answer to a read"
            got, want = bus.take(None), model[d].read(1)
            assert got == want[0], f"memory {d} gave {got}, in it is {want}"
        bus.stop()
    bus.step(200)
    place = BASE + 128
    assert t.memory_bytes(chip.data[place : place + 4 * t.MEMORY]) == b"".join(bytes(m.bytes) for m in model), "the data memory does not hold what was written"
    assert [chip.data[BASE + 64 + d] - 2 * place - t.MEMORY * d for d in range(8)] == [m.at for m in model], "a pointer is not where its memory left it"
    rest = [k for k in range(1024) if not (BASE + 64 <= k < BASE + 72 or place <= k < place + 4 * t.MEMORY)]
    assert all(chip.data[k] == before[k] for k in rest), "a word that is not of the memories was changed"
    assert chip.driven & (1 << SCL | 1 << SDA) == 0, "the wires are not free at the end"
    return bus.clock


def caught(damage):
    try:
        for seed in range(3):
            conversation(seed, 50, damage)
    except Exception:                    # an answer that is wrong, a wire held for ever, a model that stops
        return True
    return False


def read_bits(word):
    """The bits of an instruction that the chip reads, by the table of docs/ISA.md."""
    kind, field = word >> 12, lambda high, low: (word >> low) & ((1 << high - low + 1) - 1)
    if kind == 0:                                                        # say: only the letters that are counted
        return 0xFFC0 | (0x38 if field(11, 10) else 0) | (7 if field(11, 10) > 1 else 0)
    if kind == 1:
        return 0xFFF0
    if kind == 2:
        return 0xFE57 if field(6, 6) and field(4, 4) else 0xFFF0
    if kind in (3, 4, 5):
        return 0xFFFF
    if kind == 6:                                                        # with bit 9 it adds, whatever bit 8 is
        return 0xFEFF if field(9, 9) else 0xFFFF
    if kind == 7:
        operation = field(7, 4)
        return 0xFCFF if operation in (6, 7, 8) else 0xFFF0
    if kind in (8, 9):
        return 0xFFBF
    if kind == 10:
        return 0xFFE0 if field(9, 6) < 2 else 0xFFC0
    if kind == 11:
        which = field(11, 10)
        return [0xFF0F, 0xFC00, 0xFC03, 0xFF00 if field(8, 8) else 0xFD00][which]
    if kind == 12:
        return 0xFCFF
    if kind == 13:
        return 0xFF08 if field(3, 3) else 0xFFF8
    if kind == 14:
        which = field(11, 10)
        return [0xFDFF, 0xFDFF, 0xFC00, 0xFF03][which]
    which = field(11, 8)
    return {0: 0xFF00, 1: 0xFF3F, 2: 0xFF0F, 3: 0xFF00, 4: 0xFF03, 5: 0xFF3F}.get(which, 0xFFFF)


def main():
    if sys.argv[1:] == ["damage"]:
        words, begin = program()
        lines = [raw.split(";")[0].split(":")[-1].strip() for raw in t.MEMORIES.splitlines()]
        lines = [" ".join(line.split()) for line in lines if line]
        assert len(lines) == len(words) - begin
        every = [(word, bit) for word in range(len(lines)) for bit in range(16)]
        with ProcessPoolExecutor() as pool:
            results = list(pool.map(caught, every, chunksize=8))
        read = [(d, hit) for d, hit in zip(every, results) if read_bits(words[begin + d[0]]) >> d[1] & 1]
        other = [(d, hit) for d, hit in zip(every, results) if not read_bits(words[begin + d[0]]) >> d[1] & 1]
        print(f"{len(lines)} words, {len(every)} bits. The chip reads {len(read)} of them: with one of these wrong, "
              f"{sum(hit for _, hit in read)} programs are caught and {sum(not hit for _, hit in read)} are not.")
        for (word, bit), hit in read:
            if not hit:
                print(f"  not caught: word {word:3} bit {bit:2} of '{lines[word]}'")
        print(f"The chip does not read the other {len(other)} bits. {sum(hit for _, hit in other)} of them are caught all the same:")
        for (word, bit), hit in other:
            if hit:
                print(f"  caught: word {word:3} bit {bit:2} of '{lines[word]}'")
    else:
        for seed in range(int(sys.argv[1]) if sys.argv[1:] else 5):
            print(f"seed {seed}: {conversation(seed, 60)} clocks, all answers right")


if __name__ == "__main__":
    main()
