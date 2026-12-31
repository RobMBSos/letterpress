#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Exercise five independent readers, then compare complete sigrok outputs.

docker run --rm -v "$PWD":/w:ro -w /w letterpress-sigrok python3 -B test/drawn_round/check_models_astra.py
Use --python-only outside that image, or --save DIR to keep the decoder inputs.
"""

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from standards import Wrong, need

import aud_model as aud
import em4100_model as em
import flexray_model as fr
import sda2506_model as sda
import stepper_motor_model as motor


class Checks:
    def __init__(self, folder, python_only):
        self.folder = folder
        self.python_only = python_only
        self.good = self.bad = self.decoded = self.faults = 0

    def right(self, got, want):
        need(got == want, f"read {got!r}, expected {want!r}")
        self.good += 1

    def wrong(self, reason, reader, *args, **kwargs):
        try:
            reader(*args, **kwargs)
        except Wrong as error:
            need(reason in str(error), f"expected {reason}, got {error}")
            self.bad += 1
        else:
            raise AssertionError(f"reader missed {reason}")

    def decode(self, edges, rate, decoder, show, want, known=None):
        if self.python_only:
            return
        name = decoder.split(":")[0]
        path = self.folder / f"{name}-{rate}-{self.decoded + self.faults}.bin"
        with path.open("wb") as stream:
            for (t, pins), (end, _) in zip(edges, edges[1:]):
                samples = round(end * rate / 1e12) - round(t * rate / 1e12)
                stream.write(bytes([pins]) * samples)
        args = ["sigrok-cli", "-I", f"binary:numchannels=8:samplerate={rate}",
                "-i", str(path), "-P", decoder, "-A", name + "=" + show]
        proc = subprocess.run(args, check=True, text=True, capture_output=True, timeout=30)
        need(not proc.stderr, proc.stderr)
        got = [line.split(": ", 1)[-1] for line in proc.stdout.splitlines()]
        if got == want:
            self.decoded += 1
        elif known is not None and got == known:
            self.faults += 1
            print(f"DECODER FAULT {path.name} expected {want}, read {got}")
        else:
            raise AssertionError(f"{path.name} expected {want}, read {got}")
        return path


def flip(edges, start, end, mask=1):
    """Invert selected wires on [start, end), preserving observation limits."""
    levels = dict(edges)
    changed = []
    for t in sorted(levels.keys() | {start, end}):
        if t in levels:
            value = levels[t]
        pins = value ^ (mask if start <= t < end else 0)
        if not changed or pins != changed[-1][1] or t == edges[-1][0]:
            changed.append((t, pins))
    return changed


def em4100(c):
    tag = 0x123456789A
    for field in (100_000, 150_000):
        for divider in (32, 64):
            for invert in (False, True):
                wave = em.wave(tag, 4, field, divider, invert)
                c.right(em.read(wave, field, divider, invert), [tag] * 4)
                # Record from the previous stop through the next header bit.
                # This gives the edge decoder phase and two whole tags.
                half = em.half_period(field, divider)
                start, end = round(126 * half), round(386 * half)
                clip = [(0, int(invert))]
                clip += [(t - start, b) for t, b in wave if start < t < end]
                clip.append((end - start, clip[-1][1]))
                polarity = "active-low" if invert else "active-high"
                decoder = f"em4100:data=0:polarity={polarity}:coilfreq={field}:datarate={divider}"
                c.decode(clip, 3_000_000, decoder, "tag:rowparity-err:colparity-err",
                         [f"Tag: {tag:010X}"] * 2)
    wave = em.wave(tag)
    c.right(em.device(wave), tag)
    bit = 512_000_000
    for index, reason in [(3, "header"), (13, "row parity"), (60, "column parity"), (63, "stop")]:
        c.wrong(reason, em.read, flip(wave, index * bit, (index + 1) * bit))
    c.wrong("mid-bit", em.read, wave[:1] + wave[2:3] + wave[4:])
    c.wrong("off field clock", em.read, [wave[0], (bit // 2 + 1, 0)] + wave[2:])
    c.wrong("cut tag", em.read, wave[:-1])
    c.wrong("no repeat", em.device, em.wave(tag, 1))
    other = [(t + 64 * bit, b) for t, b in em.wave(tag + 1, 1)]
    c.wrong("tag changed", em.read, em.wave(tag, 1)[:-1] + other)


def stepper_motor(c):
    pulses = [(1, 1_900_000, 2_100_000), (0, 2_100_000, 1_900_000),
              (0, 2_000_000, 18_000_000), (1, 2_000_000, 2_000_000)]
    wave = motor.wave(pulses)
    c.right(motor.read(wave), [(1_900_000, 1), (5_900_000, 0), (9_900_000, -1), (29_900_000, 0)])
    c.right(motor.device(wave), 0)
    c.decode(wave, 20_000_000, "stepper_motor:step=0:dir=1", "position:speed",
             ["250000 steps/s", "1 steps", "250000 steps/s", "0 steps", "50000 steps/s", "-1 steps"])
    for high, low, reason in [(1_899_999, 2_100_001, "STEP 1"), (2_100_001, 1_899_999, "STEP 0"),
                              (2_000_000, 1_999_999, "250 kHz")]:
        c.wrong(reason, motor.read, motor.wave([(0, high, low)] + pulses[1:]))
    c.wrong("DIR setup", motor.read, motor.wave(pulses, setup=649_999))
    c.wrong("DIR hold", motor.read, motor.wave(pulses, hold=649_999))
    c.wrong("incomplete", motor.read, wave[:-2])


def aud_trace(c):
    branches = [0x12345678, 0x12345670, 0x123456A0, (0xABCDEF12, 3), 0x1234B002, 0x1234B00C]
    addresses = branches[:3] + branches[4:]
    for period in (50_000, 100_000):
        for high in (2 * period // 5, 3 * period // 5):
            for delay in (0, 40_000):
                wave = aud.wave(branches, period, high, delay)
                c.right(aud.device(wave), addresses)
                c.decode(wave, 200_000_000, "aud:audck=0:naudsync=1:audata3=5:audata2=4:audata1=3:audata0=2",
                         "dest", [f"0x{x:08X}" for x in addresses])
    for period, high, delay, reason in [(49_999, 25_000, 0, "period"), (100_001, 50_000, 0, "period"),
                                       (50_000, 19_999, 0, "duty"), (50_000, 30_001, 0, "duty"),
                                       (80_000, 40_000, 40_001, "delay")]:
        c.wrong(reason, aud.read, aud.wave(branches, period, high, delay))
    c.wrong("interrupted", aud.read, aud.wave([(0x12345678, 3)]))
    c.wrong("unknown", aud.read, flip(aud.wave([4]), 180_000, 260_000, 16))
    c.wrong("compression", aud.read, flip(aud.wave([0x14]), 340_000, 420_000, 4))


def sda2506(c):
    initial = bytes(range(128))
    ops = [("read", 42, None), ("both", 42, 123), ("read", 42, None),
           ("erase", 42, None), ("read", 42, None), ("write", 42, 17),
           ("read", 42, None), ("read", 41, None)]
    expected = [("read", 42, 42), ("erase", 42, None), ("write", 42, 123),
                ("read", 42, 123), ("erase", 42, None), ("read", 42, 255),
                ("write", 42, 17), ("read", 42, 17), ("read", 41, 41)]
    for high in (sda.HD, 60 * sda.US):
        for duration in (10_000 * sda.US, 20_000 * sda.US):
            wave = sda.wave(ops, initial, high=high, program=duration)
            c.right(sda.read(wave, initial), expected)
    decoder = "sda2506:clk=0:d=1:ce=2"
    c.decode(sda.wave(ops, initial), 800_000, decoder, "cmd:data",
             ["addr: 2A", "CB: 00", "read: 2A", "read", "2A",
              "addr: 2A", "CB: 01", "Erase: 2A", "addr: 2A", "CB: 01", "data: 7B",
              "Write to 2A: 7B", "addr: 2A", "CB: 00", "read: 2A", "read", "7B",
              "addr: 2A", "CB: 01", "Erase: 2A", "addr: 2A", "CB: 00", "read: 2A", "read", "FF",
              "addr: 2A", "CB: 01", "data: 11", "Write to 2A: 11",
              "addr: 2A", "CB: 00", "read: 2A", "read", "11",
              "addr: 29", "CB: 00", "read: 29", "read", "29"])
    # The decoder computes int(2.5 * 1e6 / samplerate). At 60 MHz it
    # takes D immediately, before tDD. Keep the same trace at both rates.
    wave = sda.wave(ops[:1], initial)
    c.right(sda.read(wave, initial), expected[:1])
    fields = ["addr: 2A", "CB: 00", "read: 2A", "read"]
    slow = c.decode(wave, 800_000, decoder, "cmd:data", fields + ["2A"])
    fast = c.decode(wave, 60_000_000, decoder, "cmd:data", fields + ["2A"], fields + ["55"])
    if not c.python_only:
        expanded = b"".join(bytes([sample]) * 75 for sample in slow.read_bytes())
        need(expanded == fast.read_bytes(), "the two captures must describe identical edges")
    for duration in (10_000 * sda.US - 1, 20_000 * sda.US + 1):
        c.wrong("program duration", sda.read, sda.wave(ops[1:2], program=duration))
    for high in (sda.HD - 1, 60 * sda.US + 1):
        c.wrong("clock high", sda.read, sda.wave(ops[:1], high=high))
    c.wrong("clock to CE", sda.read, sda.wave(ops[:1], low=5 * sda.US - 1))
    c.wrong("short low", sda.read, flip(wave, 14_999_999, 15_000_000), initial)
    c.wrong("driving", sda.read, flip(wave, 95 * sda.US, 96 * sda.US, 8), initial)
    c.wrong("wrong data", sda.read, flip(wave, 98 * sda.US, 99 * sda.US, 2), initial)
    c.wrong("cut", sda.read, wave[:-2], initial)
    c.wrong("D hold", sda.read, flip(wave, 11 * sda.US, 12 * sda.US, 2), initial)


def flexray(c):
    static = fr.Frame(553, 31, b"\x11\x55")
    c.right(fr.frame_bytes(static, "A").hex(), "222903341f1155b41c9e")
    for rate, limits in fr.TSS.items():
        for tss in limits:
            for ppm in (-1500, 1500):
                wave = fr.wave(static, rate=rate, tss=tss, ppm=ppm)
                c.right(fr.device(wave, static, rate=rate), static)
                c.decode(wave, 100_000_000, f"flexray:channel=0:bitrate={rate}",
                         "id:length:header-crc:cycle:data-byte:frame-crc",
                         ["Frame ID: 553", "Payload length: 1", "Header CRC: 0x4D0 (OK)",
                          "Cycle: 31", "Data byte 0: 0x11", "Data byte 1: 0x55",
                          "Frame CRC: 0xB41C9E (OK)"])
    for frame, channel, dts in [(static, "A", 0), (fr.Frame(1, 0, b""), "B", 0),
                                (fr.Frame(1023, 63, bytes(4), null=True, sync=True, startup=True), "A", 0),
                                (fr.Frame(2047, 5, bytes(range(254)), preamble=True), "B", 4)]:
        wave = fr.wave(frame, channel=channel, dts=dts)
        c.right(fr.read(wave, channel, dts=dts), frame)
        raw = fr.frame_bytes(frame, channel)
        header_crc = (int.from_bytes(raw[:5], "big") >> 6) & 2047
        crc = int.from_bytes(raw[-3:], "big")
        lines = ["Transmission start sequence", "FSS", "Reserved bit: 0",
                 f"Payload preamble indicator: {int(frame.preamble)}",
                 "Null frame indicator: " + ("null frame" if frame.null else "data frame"),
                 f"Sync frame indicator: {int(frame.sync)}", f"Startup frame indicator: {int(frame.startup)}",
                 f"Frame ID: {frame.identifier}", f"Payload length: {len(frame.payload) // 2}",
                 f"Header CRC: 0x{header_crc:X} (OK)", f"Cycle: {frame.cycle}"]
        lines += [f"Data byte {i}: 0x{x:02x}" for i, x in enumerate(frame.payload)]
        lines += [f"Frame CRC: 0x{crc:X} (OK)", "Frame end sequence"]
        if dts:
            lines.append("Dynamic trailing sequence")
        c.decode(wave, 100_000_000, "flexray:channel=0:channel_type=" + channel,
                 "reserved-bit:ppi:null-frame:sync-frame:startup-frame:id:length:cycle:"
                 "header-crc:frame-crc:data-byte:cid:dts:tss:fss:cid-delimiter",
                 lines + ["Channel idle delimiter"])
    wave = fr.wave(static)
    for index, reason in [(12, "TSS"), (19, "BSS"), (21, "reserved"), (41, "word count"),
                          (48, "header CRC"), (71, "frame CRC"), (119, "incomplete frame")]:
        c.wrong(reason, fr.read, flip(wave, index * 100_000, (index + 1) * 100_000))
    c.wrong("frame CRC", fr.read, wave, "B")
    c.wrong("channel idle", fr.read, wave[:-1] + [(wave[-1][0] - 102000, 1)])
    for shift in (-901, 901):
        c.wrong("tolerance", fr.read, [wave[0], (wave[1][0] + shift, 0)] + wave[2:])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python-only", action="store_true")
    parser.add_argument("--save", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        folder = args.save or Path(temp)
        folder.mkdir(parents=True, exist_ok=True)
        for test in (em4100, sda2506, stepper_motor, aud_trace, flexray):
            checks = Checks(folder, args.python_only)
            test(checks)
            need(checks.bad >= 5, "too few negative checks")
            need(args.python_only or checks.decoded, "missing decoder check")
            result = f"{test.__name__}: {checks.good} right, {checks.bad} wrong refused"
            if not args.python_only:
                result += f", {checks.decoded} sigrok matches, {checks.faults} decoder faults"
            print(result)


if __name__ == "__main__":
    main()
