#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Compare sigrok's addr-data row with the requested transfers on actual pins."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def annotations(events):
    for event in events:
        if isinstance(event, str):
            yield {"S": "Start", "Sr": "Start repeat", "P": "Stop"}[event]
            address = True
        else:
            byte, ack = event
            if address:
                direction = "read" if byte & 1 else "write"
                yield direction.title()
                yield f"Address {direction}: {byte >> 1:02X}"
                address = False
            else:
                yield f"Data {direction}: {byte:02X}"
            yield "ACK" if ack else "NACK"


def compare(rows):
    want = []
    with tempfile.NamedTemporaryFile() as tape:
        for name, edges, events in rows:
            tape.write(b'\x03'*1000)
            for (t, level), (end, _) in zip(edges, edges[1:]):
                tape.write(bytes([level]) * (round(end/10000) - round(t/10000)))
            want.extend((name, x) for x in annotations(events))
        tape.flush()
        args = ["sigrok-cli", "-I", "binary:numchannels=8:samplerate=100000000",
                "-i", tape.name, "-P", "i2c:scl=0:sda=1", "-A", "i2c=addr-data"]
        result = subprocess.run(args, text=True, capture_output=True, timeout=90, check=True)
    if result.stderr:
        raise AssertionError(result.stderr[:300])
    got = [line.split(": ", 1)[1] for line in result.stdout.splitlines()]
    for i, ((name, field), value) in enumerate(zip(want, got)):
        if field != value:
            raise AssertionError(f"{name} field {i}, expected {field}, got {value}")
    if len(want) != len(got):
        raise AssertionError(f"expected {len(want)} annotations, got {len(got)}")
    return len(got)


if __name__ == "__main__":
    rows = [json.loads(line) for line in Path(sys.argv[1]).read_text().splitlines()]
    if not rows:
        raise AssertionError("no tapes")
    count = sum(compare(rows[i:i+64]) for i in range(0, len(rows), 64))
    print("sigrok i2c matched", len(rows), "transactions and", count, "annotations")
