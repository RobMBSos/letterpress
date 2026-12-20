# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
import sys
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import programs as p
from asm import assemble
from alphabet import voice, PLAIN
import letterpress
from letterpress import Letterpress, Voice, Result, HIGH


def machine(source, cfg=None, **names):
    m = Letterpress()
    if cfg:
        source = p.LOADER + source
        m.data[:59] = cfg
    words, labels = assemble(source, names=dict(BASE=0, **names))
    m.program[:len(words)] = words
    m.write(3, 4, 7 if cfg else 0)
    m.run(1)
    return m


def connect(a, b, limit=30000, pull=HIGH):
    for _ in range(limit):
        active = a.driven | b.driven
        pins = a.levels & b.levels & (pull | active)
        a.step(pins)
        b.step(pins)
        yield pins


def crc16(data):
    crc = 65535
    for byte in data:
        for i in range(8):
            low = (crc ^ (byte >> i)) & 1
            crc >>= 1
            if low:
                crc ^= 0xa001
    return crc ^ 65535


def words(data):
    return [int.from_bytes(data[i:i+2], "little") for i in range(0, len(data), 2)]


class Protocols(unittest.TestCase):
    def test_uart(self):
        a = machine(p.UART_TX, p.uart(115200, tx=0))
        b = machine(p.UART_RX, p.uart(115200, rx=0))
        for x in (0x53, 0, 255):
            a.write(2, 0, x)
            for _ in connect(a, b, 8000):
                if b.threads[0].outbox is not None:
                    break
            self.assertEqual(b.threads[0].outbox, x)
            b.read(2, 0)

    def test_ethernet(self):
        frame = bytes(range(60))
        a = machine(p.ETH_TX, p.ethernet(tx=(0, 1)), WORDS32=15)
        b = machine(p.ETH_RX, p.ethernet(rx=(0, 1)))
        a.data[64:94] = words(frame)
        for _ in connect(a, b, 8000):
            if b.threads[0].outbox is not None:
                break
        self.assertEqual(b.threads[0].outbox, 64)
        self.assertEqual(b.data[64:96], words(frame + zlib.crc32(frame).to_bytes(4, "little")))
        self.assertEqual(b.threads[0].voice.crc, 0xc704dd7b)

    def test_usb(self):
        data = bytes.fromhex("ffff 00ff 7eff 3210")
        a = machine(p.USB_HOST, p.usb_low_speed(0, 1), TOKEN=0xfffa)
        b = machine(p.USB_DEVICE, p.usb_low_speed(0, 1), TOKEN=0xfffa)
        b.data[64:68] = words(data)
        wire = []
        for pins in connect(a, b, 14000, HIGH ^ 1):
            if b.driven & 3:
                wire.append(b.levels & 3)
            if a.threads[0].halted and b.threads[0].halted:
                break
        self.assertEqual(a.threads[0].outbox, 69)
        self.assertEqual(a.data[64:69], words(data)+[crc16(data)])
        self.assertEqual(b.data[80] >> 8, 0x69)
        self.assertEqual(b.data[81], 0xfffa)
        self.assertEqual(b.threads[0].outbox >> 8, 0xd2)
        levels = wire[20::40]
        self.assertEqual(levels[:8], [1,2,1,2,1,2,1,1])
        ones = stuffed = 0
        for prev, cur in zip(levels, levels[1:]):
            if not cur:
                break
            if ones == 6:
                self.assertNotEqual(prev, cur)
                stuffed += 1
            ones = ones+1 if cur == prev else 0
        self.assertGreater(stuffed, 0)

    def test_i2c(self):
        a = machine(p.I2C_CONTROLLER, p.i2c_controller(0, 1))
        b = machine(p.I2C_TARGET, p.i2c_target(0, 1), SCL=0, SDA=1, FIRST=0xa5, SECOND=0x38)
        got = []
        stretch = 0
        for pins in connect(a, b, 10000):
            stretch += bool(b.driven & 1 and a.levels & 1)
            if a.threads[0].outbox is not None:
                got.append(a.read(2, 0))
            if a.threads[0].halted:
                break
        self.assertGreater(stretch, 800)
        self.assertEqual([x & 255 for x in got[:2]], [0xa5, 0x38])
        self.assertEqual(got[2] & 3, 3)

    def test_memories(self):
        # Eight I2C memories in one program: every kind of talk once, then some at random.
        import memories
        self.assertGreater(memories.conversation(0, len(memories.KINDS) + 6), 50000)


def advance(m, clocks=4, pins=HIGH):
    for _ in range(clocks):
        m.step(pins)


def configured(**kw):
    v = Voice()
    n = kw.pop("length", 1)
    letters = kw.pop("letters", [("0", "x"), ("1", "x")])
    table = kw.pop("table", PLAIN)
    opts = dict(hear=(0, 1), say=(0, 1), most=0, track=False)
    opts.update(kw)
    v.cfg = voice(n, letters, table, **opts)
    return v


def issue(v, source, samples=()):
    v.queue = assemble(source)[0][0]
    v.ready = 0
    v.advance(HIGH, HIGH, False)
    for x in samples:
        v.advance(x, x, False)


class Immediate(unittest.TestCase):
    """Tests that follow a voice clock by clock take away the clocks that the chip needs between a
    thread and its voice. The tests of Voices whose names say a number of clocks put them back."""

    def setUp(self):
        self.kept = letterpress.QUEUE_DELAY, letterpress.SAID_DELAY, letterpress.RESULT_DELAY
        letterpress.QUEUE_DELAY = letterpress.SAID_DELAY = letterpress.RESULT_DELAY = 0

    def tearDown(self):
        letterpress.QUEUE_DELAY, letterpress.SAID_DELAY, letterpress.RESULT_DELAY = self.kept


class Instructions(Immediate):
    def test_alu(self):
        for op, expected in enumerate([0x1234, 0x9235, 0x6dcd, 0, 0x9235, 0x9235,
                                       0x8000, 1, 0x8000, 0x6dcd, 0x3412, 0xedcb]):
            with self.subTest(op=op):
                m = machine("halt")
                m.program[0] = 0x710f | op << 4
                t = m.threads[0]
                t.r[:2] = [0x8001, 0x1234]
                m.step()
                self.assertEqual(t.r[0], 0x8001 if op == 9 else expected)
                self.assertEqual((t.zero, t.negative), (not expected, expected >= 32768))
        m.program[1] = 0x7088
        advance(m)
        self.assertEqual(t.r[0], 0xedc3)

    def test_immediates(self):
        m = machine("ldi r0 0\nldih r0 128\nnot r1 r0\nnot r1\nldi r0 128\naddi r0 -128")
        t = m.threads[0]
        advance(m, 8)
        self.assertEqual((t.r[0], t.zero, t.negative), (32768, False, False))
        advance(m, 16)
        self.assertEqual((t.r[0], t.zero, t.negative), (0, True, True))

    def test_addressing(self):
        m = machine("st r0 r1 63 +\nld r2 r1 62 +\ncfg r2 58\ncfg r2 [r3]\nhalt")
        t = m.threads[0]
        t.r = [0xbeef, 65535, 0, 64]
        advance(m, 20)
        self.assertEqual((m.data[62], t.r[2], t.r[1]), (0xbeef, 0xbeef, 1))
        self.assertEqual((t.voice.cfg[58], t.voice.cfg[0]), (0xbeef, 0xbeef))
        self.assertTrue(t.halted)

    def test_flow(self):
        m = machine("call sub\njmp end\nsub: ldi r1 2\nloop: dbnz r1 loop\nret\nend: halt")
        t = m.threads[0]
        advance(m, 28)
        self.assertEqual((t.halted, t.r[1], t.ret), (True, 0, 1))
        for pc, word, dest in [(511, 0x407f, 126), (0, 0x4080, 384),
                               (511, 0xe400, 0), (0, 0xc0ff, 511)]:
            t.halted = False
            t.pc = pc
            m.program[pc] = word
            advance(m)
            self.assertEqual(t.pc, dest)
        self.assertEqual((t.ret, t.r[0]), (0, 65535))

    def test_conditions(self):
        for flags in (False, True):
            for cond in range(16):
                m = machine("halt")
                t = m.threads[0]
                t.bad = t.negative = t.zero = t.voice.brk = flags
                t.voice.crc = int(not flags)
                t.inbox = 1 if flags else None
                t.outbox = None if flags else 1
                if flags:
                    t.voice.queue = t.voice.ready = 0
                m.signals = [flags]*4
                m.program[0] = 0x4002 | cond << 8
                m.step()
                taken = cond == 0 or flags != (cond in (2, 4, 6))
                self.assertEqual(t.pc, 2 if taken else 1, (flags, cond))

    def test_result(self):
        m = machine("getl r0\nbl 7 next\nhalt\nnext: stat r1\ngeth r2 pop\nbnl 6 end\nhalt\nend: halt")
        t = m.threads[0]
        advance(m)
        self.assertEqual(t.pc, 0)
        t.voice.result = Result(0xfacebeef, True, 7, 32)
        advance(m, 20)
        self.assertEqual(t.r[:3], [0xbeef, 0xe807, 0xface])
        self.assertEqual(t.pc, 7)
        self.assertIsNone(t.voice.result)

    def test_moves(self):
        m = machine("crc 1\ncrch r0\ncrc 32\ncrcl r1\ncrczero\nwear r2\ntime r3\npins r0")
        t = m.threads[0]
        t.voice.wear = 32
        advance(m, 16, 5)
        self.assertEqual(t.r[:2], [32768, 65535])
        advance(m, 16, 5)
        self.assertEqual((t.voice.crc, t.r), (0, [8197, 65535, 32, 1]))

    def test_slots_and_signals(self):
        m = machine("wait flag 3\nhalt\nsignal 3\nhalt")
        for i in range(1, 4):
            m.write(3, 4+i, 2)
        m.run(15)
        for i in range(4):
            m.step()
            self.assertEqual([t.pc for t in m.threads], [0]+[3]*i+[2]*(3-i))
        m.step()
        self.assertFalse(m.signals[3])
        self.assertEqual(m.threads[0].pc, 1)

    def test_timer(self):
        m = machine("timer set r1\nwait timer\ntimer add r1\nwait pin 0 0 timer\nwait break timer\nhalt")
        m.clocks = (1 << 20)-16
        t = m.threads[0]
        t.r[1] = 1
        advance(m, 16)
        self.assertEqual((t.pc, t.mark, m.now), (1, 0, 0))
        advance(m, 16)
        self.assertEqual((t.pc, t.mark), (3, 1))
        advance(m, 12)
        self.assertTrue(t.halted)
        self.assertTrue(t.passed(32768))
        self.assertFalse(t.passed(32769))

    def test_watch(self):
        m = machine("timer set r1 watch\nhunt 1 0\ngetl r0\nsay 1\ngeth r2 pop\ntimer add r3\nsay 0")
        t = m.threads[0]
        t.r[1] = 1
        t.voice = configured()
        advance(m, 16)
        self.assertTrue(t.voice.busy)
        advance(m, 12)
        self.assertEqual((t.pc, t.bad, t.last, t.held, t.voice.busy), (5, True, 7, True, False))
        m.clocks += 32768*16
        self.assertFalse(t.passed(m.now))
        advance(m, 8)
        self.assertFalse(t.held or t.watch)
        self.assertEqual(t.voice.level[0], 0)

    def test_wait_pin_break(self):
        m = machine("wait pin 1 0\nwait break\nstate 15\nabort")
        t = m.threads[0]
        advance(m, 8, 0)
        self.assertEqual(t.pc, 1)
        advance(m)
        self.assertEqual(t.pc, 1)
        t.voice.brk = True
        advance(m, 12)
        self.assertEqual((t.voice.brk, t.voice.tx, t.voice.rx, t.voice.level), (False, 15, 15, [2,2]))

    def test_full_queue(self):
        m = machine("say 1\nsay 0\nsay 1\nwait voice")
        t = m.threads[0]
        t.voice = configured(length=16)
        advance(m, 17)
        self.assertEqual((t.pc, t.voice.level[0]), (2, 0))
        advance(m)
        self.assertEqual((t.pc, t.voice.queue), (3, 64))

    def test_queue(self):
        m = machine("putl r0\nputh r1\nsay 0\nspell 1\nputl r2\nwait voice\nhalt")
        t = m.threads[0]
        t.voice = configured(length=16)
        t.r = [1, 2, 0, 0]
        advance(m, 24)
        self.assertEqual((t.pc, t.voice.buffer), (4, 0x20001))
        m.step()
        self.assertEqual(t.voice.level[0], 1)
        advance(m, 8)
        self.assertEqual((t.pc, t.voice.buffer), (5, 0x20000))
        advance(m, 8)
        self.assertEqual(t.pc, 5)
        advance(m, 8)
        self.assertTrue(t.halted)
        self.assertEqual(t.voice.level[0], 1)


class Voices(Immediate):
    """What a voice says and judges, tick by tick."""

    def test_a_command_that_speaks_begins_four_clocks_later(self):
        def first_level():
            m = machine("say 1\nhalt")
            t = m.threads[0]
            t.voice = configured(length=16)
            for clock in range(20):
                m.step()
                if t.voice.level[0] == 1:
                    return clock

        at = first_level()
        letterpress.QUEUE_DELAY = self.kept[0]
        self.assertEqual(first_level() - at, 4)

    def test_a_voice_stays_busy_four_clocks_after_its_last_letter(self):
        def busy():
            v = configured(length=2)
            issue(v, "say 0")
            clocks = 0
            while v.busy:
                v.advance(0, 0, False)
                clocks += 1
            return clocks

        short = busy()
        letterpress.SAID_DELAY = self.kept[1]
        self.assertEqual(busy() - short, 4)

    def test_a_result_reaches_the_thread_two_clocks_later(self):
        letterpress.RESULT_DELAY = self.kept[2]
        v = configured(length=2)
        issue(v, "read 1", [1, 1])
        self.assertEqual((v.busy, v.result), (False, None))     # judged, and not yet known to the thread
        v.advance(1, 1, False)
        self.assertEqual(v.result, None)
        v.advance(1, 1, False)
        self.assertEqual(v.result, Result(1 << 31, False, 1, 1))

    def test_mask_and_ties(self):
        v = configured(length=16, letters=[("0", "0"), ("0", "0")])
        self.assertEqual(v.nearest(), (32, 0))
        v.configure(58, 2)
        self.assertEqual(v.nearest(), (32, 1))
        v.configure(58, 0)
        self.assertEqual(v.nearest(), (63, 0))
        v = configured(length=3, letters=[("xw1", "001")], mask=0x20007)
        self.assertEqual(v.nearest(), (1, 0))
        v.window = [0, 0]
        self.assertEqual(v.nearest(), (1, 0))

    def test_hunt(self):
        v = configured(length=2, track=True)
        v.wear, v.tx = 12, 9
        issue(v, "hunt 2 1", [0])
        self.assertFalse(v.busy)  # the letter had ended on the last tick before the command
        v = configured(length=2, track=True)
        v.wear, v.tx = 12, 9
        for x in (0, 0):
            v.advance(x, x, False)
        v.queue, v.ready = assemble("hunt 2 1")[0][0], 0
        for x in (0, 1, 0):
            v.advance(x, x, False)
        self.assertTrue(v.busy)
        self.assertIsNone(v.hunt)  # 10 ties, nearest is zero outside mask
        v.advance(1, 0, False)
        self.assertIsNone(v.hunt)
        v.advance(1, 1, False)
        self.assertTrue(v.busy)
        v.advance(1, 1, False)
        self.assertEqual((v.busy, v.age, v.wear, v.rx, v.result), (False, 1, 0, 9, None))
        v = configured(length=16, letters=[("0", "x")], most=15)
        issue(v, "hunt 1 15", [1])
        self.assertTrue(v.busy)
        v.advance(0, 1, False)
        self.assertFalse(v.busy)

    def test_track(self):
        for samples, age in [([0,0,1,1], 2), ([0,0,0,0], 1), ([1,0,0,0], 0)]:
            v = configured(length=3, track=True, letters=[("0","x")], most=1)
            issue(v, "read 1")
            v.window[0] = 0
            for x in samples:
                v.advance(x, x, False)
            self.assertEqual((v.age, v.result.bad), (age, False))
        v = configured(length=2, track=True, letters=[("01","x")], most=1)
        issue(v, "read 1", [1,0,1])
        self.assertEqual(v.age, 0)

    def test_table(self):
        v = configured(table=[(1, 1, 1, 2, 1)])
        issue(v, "read 1", [1])
        self.assertEqual((v.rx, v.result), (1, Result(0, False, 1, 1)))
        v = configured(table=[(0,1,1,1,0), *PLAIN])
        issue(v, "read 1", [1])
        self.assertTrue(v.result.bad)
        issue(v, "read 1", [0,1])
        self.assertEqual(v.result, Result(1 << 31, False, 1, 1))
        issue(v, "read 2 raw", [0,0])
        self.assertEqual(v.result, Result(1 << 31, False, 0, 0))
        issue(v, "sync 1 1", [1,0,1])
        self.assertTrue(v.busy)
        v.advance(1, 1, False)
        self.assertFalse(v.busy)

    def test_sync_counts_the_letter_before_it(self):
        v = configured()
        issue(v, "hunt 2 0", [0, 1])
        issue(v, "sync 1 1", [1])
        self.assertEqual((v.busy, v.result.letter), (False, 1))

    def test_bad_drops_queue(self):
        v = configured(length=2, letters=[("0","x")])
        issue(v, "read 2", [0,0,0])
        v.queue = 0
        v.advance(1, 0, False)
        self.assertEqual((v.result, v.wear, v.busy), (Result(0, True, 0, 1), 1, False))

    def test_crc_and_order(self):
        v = configured(poly=0x12345678, table=[(0,1,0,1,0), *PLAIN])
        v.buffer = 1
        issue(v, "spell 1 crc")
        self.assertEqual((v.crc, v.level[0]), (0, 0))
        v.advance(0, 0, False)
        self.assertEqual((v.crc, v.level[0]), (0x12345678, 1))
        v = configured(msb=True, crc_inv=True, poly=3)
        v.crc = 0x80000001
        issue(v, "spell 1 sendcrc")
        self.assertEqual((v.crc, v.level[0]), (2, 0))
        v.advance(0, 0, False)
        v.crc = 0
        issue(v, "read 32 crc", [0]*31+[1])
        self.assertEqual((v.result, v.crc), (Result(1, False, 1, 32), 3))

    def test_rate_and_edges(self):
        v = configured(rate=1)
        issue(v, "say 0 1 0")
        v.phase = 65534
        v.advance(0, 0, False)
        self.assertEqual(v.level[0], 0)
        v.advance(0, 0, False)
        self.assertEqual((v.phase, v.level[0]), (0, 1))
        for mode, counts in [("rise", [1,1]), ("fall", [0,1]), ("both", [1,2])]:
            v = configured(ticks=mode, length=4)
            issue(v, "read 1")
            for x, count in zip([1,0], counts):
                v.advance(x, 1-x, False)
                self.assertEqual(v.age, count)

    def test_fractional_rate(self):
        v = configured(rate=40000)
        issue(v, "say 0 1")
        v.queue = 0
        levels = []
        for _ in range(5):
            v.advance(0, 0, False)
            levels.append(v.level[0])
        self.assertEqual(levels, [0,1,1,0,0])
        self.assertEqual(v.phase, 3392)
        self.assertIsNone(v.cmd)      # the command is over. The voice stays busy for the lag of its echo.

    def test_tied_phase(self):
        v = configured(length=2, track=True, letters=[("10","x"), ("01","x")])
        issue(v, "read 1", [0,0,1])
        self.assertEqual((v.age, v.result.letter), (2,0))

    def test_wait_tick(self):
        v = configured(rate=32768, letters=[("w","w"), ("0","0")])
        issue(v, "say 0 1")
        for _ in range(10):
            v.advance(1, 1, False)
        self.assertTrue(v.waiting)
        v.advance(3, 1, False)
        self.assertEqual((v.waiting, v.phase), (False, 0))
        v.advance(3, 3, False)
        self.assertEqual(v.level, [3,3])
        v.advance(3, 3, False)
        self.assertEqual(v.level, [0,0])

    def test_echo(self):
        v = configured(lag=15)
        issue(v, "say 0 x")
        v.queue = 0
        for _ in range(14):
            v.advance(0, 0, False)
        self.assertIsNone(v.result)
        self.assertIsNotNone(v.queue)
        v.advance(1, 0, False)
        self.assertEqual(v.result, Result(0, False, 1, 0))
        self.assertIsNone(v.queue)

    def test_break(self):
        for cmd in ("say 1", "say 1 x", "spell 1 x", "hunt 1 0", "read 1"):
            v = configured(brk=("rise", 1))
            issue(v, cmd)
            v.advance(2, 0, False)
            self.assertTrue(v.brk)
            self.assertEqual(v.level, [2,2])
            self.assertEqual(v.result, None if cmd == "say 1" else Result(0,True,7,0))
        for before, after, hit in [(0,3,False), (3,0,False), (3,1,True), (1,3,True)]:
            v = configured(brk=("edge", 1))
            v.advance(after, before, False)
            self.assertEqual(v.brk, hit)


class Host(unittest.TestCase):
    def test_pins(self):
        m = machine("pin 0 low\npin 8 high\npin 0 release")
        self.assertEqual(m.step(0), (HIGH-1, 1))
        m.step(0)
        self.assertEqual(m.inputs, HIGH)
        m.step(0)
        self.assertEqual(m.inputs, 8192)
        advance(m, 6)
        self.assertEqual((m.levels, m.driven), (HIGH, 256))
        a,b = m.threads[:2]
        a.voice = configured(say=(8,8))
        a.voice.level = [1,0]
        self.assertFalse(m.outputs()[0] & 256)
        b.voice = configured(say=(8,14), drain=(True,False), hear=(14,15))
        b.voice.level = [1,0]
        b.voice.sample(0)
        self.assertEqual(b.voice.window, [65535,65535])
        self.assertEqual(m.outputs(), (HIGH,0))

    def test_host(self):
        m = machine("in r0\nout r0\nout r0\nhalt")
        advance(m)
        self.assertEqual(m.threads[0].pc, 0)
        m.write(2, 0, 23)
        m.write(2, 0, 45)
        self.assertEqual(m.read(3, 1), 16)
        m.write(3, 2, 1)
        advance(m, 12)
        self.assertTrue(m.irq)
        self.assertEqual(m.threads[0].pc, 2)
        self.assertEqual(m.read(2, 0), 23)
        self.assertFalse(m.irq)
        advance(m, 8)
        m.write(3, 2, 16)
        self.assertTrue(m.irq)
        m.run(15)
        m.write(0, 512, 77)
        self.assertEqual(m.program[0], 77)
        m.run(0)
        self.assertEqual((m.read(2, 0), m.threads[0].r[0]), (23,23))
        m.run(15)
        m.write(0, 0, 99)
        self.assertEqual((m.program[0], m.read(3, 3)), (77,3))
        m.write(3, 3, 1)
        self.assertEqual(m.errors, 2)
        m.write(3, 0, 16)
        self.assertEqual((m.read(3, 0), m.read(3, 12)), (0,0x4c50))

    def test_spi(self):
        m = Letterpress()
        def transfer(*fields):
            result = []
            for field in fields:
                x = 0
                for i in reversed(range(16)):
                    bit = field >> i & 1
                    for clk in (0,1):
                        for _ in range(3):
                            m.step(ui=2*bit+clk)
                    x = x << 1 | m.miso
                result.append(x)
            m.step()
            return result
        transfer(0x43ff, 0x1234, 0xabcd)
        self.assertEqual(transfer(0x63ff,0,0,0)[2:], [0x1234,0xabcd])
        m.threads[2].outbox = 123
        self.assertEqual(transfer(0xa002,0,0)[2], 123)
        self.assertIsNone(m.threads[2].outbox)

    def test_data_arbitration(self):
        m = machine("ld r0 r1\nhalt")
        m.host_request = (0, 42)
        m.step()
        self.assertEqual(m.data[0], 0)
        m.step()
        self.assertEqual(m.data[0], 42)
        self.assertEqual(m.threads[0].r[0], 0)

    def test_stop(self):
        m = machine("pin 2 low\nldi r0 1\ntimer set r0 watch\nhalt")
        t = m.threads[0]
        t.voice.configure(58, 255)
        m.write(2, 0, 99)
        advance(m, 20)
        self.assertTrue(t.held and t.halted)
        m.run(0)
        self.assertFalse(t.held or t.watch or t.halted)
        self.assertEqual((t.r[0], t.voice.cfg[58], t.inbox, m.outputs()), (1,255,99,(HIGH-4,4)))

    def test_seed(self):
        from random_programs import generate
        for seed in range(5):
            case = generate(seed, 2500)
            self.assertEqual(case, generate(seed, 2500))
            m = Letterpress()
            m.program, m.data = case["program"], case["data"]
            for i, start in enumerate(case["starts"]):
                m.write(3, 4+i, start)
            m.run(15)
            changes = dict(case["changes"])
            pins = HIGH
            for clock in range(case["clocks"]):
                pins = changes.get(clock, pins)
                m.step(pins | m.levels & 255)
            self.assertTrue(all(t.voice.cfg[58] for t in m.threads))


if __name__ == "__main__":
    unittest.main()

