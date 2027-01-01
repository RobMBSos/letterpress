#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Read recorded bus levels with sigrok. Check signalling and packet summaries."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

NAMES = {0xe1: "OUT", 0x69: "IN", 0x2d: "SETUP", 0xc3: "DATA0", 0x4b: "DATA1",
         0xd2: "ACK", 0x5a: "NAK", 0x1e: "STALL"}
PACKETS = "out in sof setup data0 data1 data2 mdata ack nak stall nyet pre err split ping reserved invalid"


def label(raw):
    if raw == "reset":
        return "Reset"
    if raw == "invalid":
        return "invalid chip packet"
    if not raw:
        return "Keep-alive"
    pid, *body = bytes.fromhex(raw)
    name = NAMES[pid]
    if name.startswith("DATA"):
        return name + " [" + "".join(f" {v:02X}" for v in body[:-2]) + " ]"
    if name in ("OUT", "IN", "SETUP"):
        field = body[0] + 256*body[1]
        return f"{name} ADDR {field & 127} EP {(field >> 7) & 15}"
    return name


def annotations(rows, stack, show):
    with tempfile.NamedTemporaryFile() as tape:
        for _, _, edges, _ in rows:
            tape.write(bytes([1])*600)
            start = edges[0][0]
            prev = 0
            for (_, level), (end, _) in zip(edges, edges[1:]):
                pos = round((end-start)*.06)
                tape.write(bytes([level]) * (pos-prev))
                prev = pos
        tape.write(bytes([1])*600)
        tape.flush()
        command = ["sigrok-cli", "-I", "binary:numchannels=8:samplerate=60000000",
                   "-i", tape.name, "-P", stack, "-A", show]
        proc = subprocess.run(command, capture_output=True, text=True, timeout=90, check=True)
    if proc.stderr:
        raise AssertionError(proc.stderr[:300])
    return [line.split(": ", 1)[1] for line in proc.stdout.splitlines() if ": " in line]


def compare(rows, signals):
    stack = "usb_signalling:dp=1:dm=0:signalling=low-speed"
    show = "usb_signalling=keep-alive:reset"
    if not signals:
        stack += ",usb_packet:signalling=low-speed"
        show = "usb_packet=sync-err:crc5-err:crc16-err:" + ":".join(
            "packet-" + name for name in PACKETS.split())
    got = annotations(rows, stack, show)
    want = [label(raw) for _, _, _, raw in rows]
    if got != want:
        i = next((i for i, (a, b) in enumerate(zip(got, want)) if a != b), min(len(got), len(want)))
        raise AssertionError(f"{rows[min(i, len(rows)-1)][:2]} field {i} wanted {want[i:i+2]}, got {got[i:i+2]}")


def requests(rows, role, count):
    """Eight successful control transfers through GET_REPORT, or one on gates."""
    group = []
    bodies = []
    for row in rows:
        name, _, _, raw = row
        if name != role or raw in ("", "reset"):
            continue
        if raw.startswith("2d"):
            if len(bodies) == count:
                break
            bodies.append([])
        elif raw.startswith(("c3", "4b")):
            bodies[-1].append(bytes.fromhex(raw)[1:-2])
        group.append(row)
    if len(bodies) != count:
        raise AssertionError(f"{role} has {len(bodies)} SETUPs, expected {count}")
    want = []
    for setup, *data in bodies:
        direction = "in" if setup[0] & 128 else "out"
        fields = "".join("[" + "".join(f" {x:02X}" for x in part) + " ]"
                         for part in (setup, b"".join(data)))
        want.append(f"SETUP {direction}: {fields} : ACK")
    stack = "usb_signalling:dp=1:dm=0:signalling=low-speed,usb_packet:signalling=low-speed,usb_request"
    got = annotations(group, stack, "usb_request")
    if got != want:
        raise AssertionError(f"{role} control requests wanted {want}, got {got}")
    print("sigrok", role, "control requests", len(got), "matched")


if __name__ == "__main__":
    rows = [json.loads(line) for line in Path(sys.argv[1]).read_text().splitlines()]
    if sys.argv[2:] == ["--enumerate"] or sys.argv[2:] == ["--smoke"]:
        mode = sys.argv[2][2:]
        for side in ("device", "host"):
            requests(rows, f"{side}-{mode}", 1 if mode == "smoke" else 8)
        sys.exit(0)
    if not any(row[1] == "chip" and row[3] not in ("", "reset") for row in rows):
        sys.exit("No chip packets")
    for role in ("chip", "peer"):
        for signals in (False, True):
            group = [r for r in rows if r[1] == role and (r[3] in ("", "reset")) == signals]
            for i in range(0, len(group), 128):
                compare(group[i:i+128], signals)
            print("sigrok", role, "signalling" if signals else "packets", len(group), "matched")
    # Preserve out-of-tolerance captures. Decoder lock on those is an
    # observation, separate from comparison of *all* chip transmissions.
    stress = [r for r in rows if r[1] == "stress"]
    if stress:
        differences = 0
        for row in stress:
            try:
                compare([row], False)
            except AssertionError as error:
                if not differences:
                    print("First out-of-spec peer difference", error)
                differences += 1
        print("sigrok out-of-spec peer packets", len(stress), "differences", differences)
    print("Deliberately malformed or misaddressed peer stimuli excluded", sum(r[1] == "fault" for r in rows))
