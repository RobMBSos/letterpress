#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Draws docs/area.png: every cell of a layout in the colour of its block, and prints the share of each block.

    python3 tools/area.py runs/mine/final [out.png] [name=x,y ...]

The folder is the result of a layout run. It needs its def/ and nl/: the places are in the DEF and the connections in the netlist.
The GDS has no names of cells, so it can not say which cell is which. `name=x,y` moves a label to this place, in micrometres
from the upper left corner. Without it a label goes to where its block is densest. The picture in docs/ has

    Voice_0=960,540 Voice_1=219,612 Voice_2=219,352 Voice_3=421,122 Threads=1289,433 Host=1348,621

A gate counts for the block whose registers it feeds, and if these are several, for the one that it comes from.

Needs Pillow, rsvg-convert, and the LEF files of the process in PDK_ROOT (default: deps/pdk, where tools/harden.sh puts them)."""

import base64
import io
import os
import re
import subprocess
import sys
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUTPINS = {"X", "Y", "Q", "Q_N", "L_HI", "L_LO", "A_DOUT", "Z"}
VOICE, MATCHER = ("#9db8f2", "#7fc4e8"), ("#1a4fd0", "#0b2f8a")          # two tints, so that neighbours differ
THREADS, HOST, MEMORY, CLOCK, EMPTY = "#e08a00", "#111111", "#5f6672", "#cdd0d6", "#ffffff"
SHARES = [("4 voices, without their matchers", ("voice",)), ("4 matchers", ("matcher",)), ("4 threads", ("threads",)), ("2 memories", ("memory",)),
          ("Host port, pins and the rest", ("host", "top", "pins", "shared", "none", "before a memory")), ("Clock tree and buffers", ("clock", "hold", "buffers"))]  # fmt: skip


def sizes():
    pdk = Path(os.environ.get("PDK_ROOT", ROOT / "deps/pdk"))
    found = {}
    for pattern in ("sg13cmos5l_stdcell.lef", "RM_IHPSG13_1P_512x16_c2_bm_bist.lef", "RM_IHPSG13_1P_1024x16_c2_bm_bist.lef"):
        path = next(iter(sorted(pdk.rglob(f"ihp-sg13cmos5l/libs.ref/*/lef/{pattern}"))), None)
        if not path:
            sys.exit(f"{pattern} is not in {pdk}")
        name = None
        for line in path.read_text().splitlines():
            if m := re.match(r"\s*MACRO (\S+)", line):
                name = m[1]
            elif (m := re.match(r"\s*SIZE\s+([\d.]+)\s+BY\s+([\d.]+)", line)) and name:
                found[name] = float(m[1]), float(m[2])
    return found


def kind(cell):
    for name, pattern in (("memory", "^RM_"), ("register", "dfrb|dlh"), ("tie", "_tie"), ("fill", "fill|decap|antenna"), ("buffer", "_buf_|dlygate")):
        if re.search(pattern, cell):
            return name
    return "gate"


def owner(net):
    """The block of the register that drives a net. The names are those of the Verilog."""
    if m := re.match(r"threads\.voices\[(\d)\]\.v\.(.*)", net):
        if re.match(r"matcher\.d\[|d0\[|b0\[", m[2]):
            return f"matcher{m[1]}"
        if re.match(r"(cfg_we|cmd_v|tx_we|crc_start|state_set|res_take|brk_clr)$|cfg_d", m[2]):   # registers of core.sv
            return "threads"
        return f"voice{m[1]}"
    if m := re.match(r"threads\.(?:res_v|res_bad|a_o|a_oe|b_o|b_oe|brk|res_d|crc|res_n|res_last|say_a|say_b)\[(\d)\]", net):
        return f"voice{m[1]}"
    if m := re.match(r"(?:port\.)?(wear|last)\[(\d+)\]", net):
        return f"voice{int(m[2]) // (6 if m[1] == 'wear' else 3)}"
    if re.match(r"threads\.|(halted|out_v|out_d|in_take|d_en|d_we|d_addr|d_wdata|data_memory\.wdata)\b", net):
        return "threads"
    if re.match(r"port\.|(in_v|in_d|out_take|m_|irq|core_rst$|start|run|uo_out\[[01]\]|clear)", net):
        return "host"
    return "top" if re.match(r"(pin_|rst|core_rst_q)", net) else None


def blocks_of(netlist):
    """{instance: (cell, block)} of a flat netlist."""
    sys.setrecursionlimit(100_000)
    text = netlist[netlist.index(";"):]
    clean = lambda net: net.lstrip("\\").replace(" ", "")  # noqa: E731
    cells = {}
    for m in re.finditer(r"^\s*((?:sg13|RM_)\w+)\s+(\\\S+ |\w+)\s*\((.*?)\);", text, re.S | re.M):
        pins = {pin: [clean(n.strip()) for n in nets.strip().strip("{}").split(",") if n.strip()]
                for pin, nets in re.findall(r"\.(\w+)\s*\(([^()]*)\)", m[3])}  # fmt: skip
        cells[m[2].strip().lstrip("\\")] = m[1], pins
    driver, loads, drives, takes = {}, defaultdict(list), {}, {}
    for name, (_, pins) in cells.items():
        drives[name] = [n for pin, nets in pins.items() if pin in OUTPINS for n in nets]
        takes[name] = [n for pin, nets in pins.items() if pin not in OUTPINS for n in nets]
        driver.update((n, name) for n in drives[name])
        for n in takes[name]:
            loads[n].append(name)
    kinds, block = {name: kind(cell) for name, (cell, _) in cells.items()}, {}

    def behind(net):                                                      # the net, and its copies behind buffers
        seen, todo = set(), [net]
        while todo:
            net = todo.pop()
            yield net
            for name in loads.get(net, []):
                if kinds[name] == "buffer" and name not in seen:
                    seen.add(name)
                    todo += drives[name]

    for name, what in kinds.items():
        if what == "memory":
            block[name] = "memory"
        elif what == "register":
            block[name] = next((b for net in drives[name] for b in map(owner, behind(net)) if b), None)
            if not block[name]:
                sys.exit(f"no block for the register {name}, {drives[name]}")

    @lru_cache(None)
    def feeds(net):
        found = {"host" if net in ("uo_out[0]", "uo_out[1]") else "pins"} if re.match(r"uo_out|uio_o", net) else set()
        for name in loads.get(net, []):
            if name in block:
                found.add(block[name])
            elif kinds[name] in ("gate", "buffer"):
                found = found.union(*map(feeds, drives[name]))
        return frozenset(found)

    @lru_cache(None)
    def comes(net):
        name = driver.get(net)
        if name is None:
            return frozenset(["pins"] if net.startswith("ui") else [])
        if name in registers:
            return frozenset([block[name]])
        return frozenset() if kinds[name] == "tie" else frozenset().union(*map(comes, takes[name]))

    registers, rest = set(block), {}
    for name, what in kinds.items():
        if what == "fill":
            rest[name] = "fill"
        elif what in ("gate", "tie") and not name.startswith("clk"):
            to, source = (frozenset().union(*map(f, drives[name])) for f in (feeds, comes))
            voice = [{re.sub(r"\D", "", b) for b in some} for some in (to, source)]   # a voice and its own matcher count as the voice
            if len(to) == 1:
                rest[name], = to
            elif not to:
                rest[name] = "none"
            elif len(source) == 1:
                rest[name], = source
            else:
                rest[name] = next((f"voice{min(v)}" for v in voice if len(v) == 1 and "" not in v), "shared")
        elif what != "memory" and what != "register":
            rest[name] = "clock" if re.match("clk|delaybuf", name) else "hold" if name.startswith("hold") else "buffers"
    both = {**rest, **block}
    return {name: (cell, both[name]) for name, (cell, _) in cells.items()}


def colour(block):
    if block[:-1] in ("voice", "matcher"):
        return (VOICE if block[:-1] == "voice" else MATCHER)[int(block[-1]) % 2]
    return {"memory": MEMORY, "threads": THREADS, "host": HOST, "top": HOST, "pins": HOST, "fill": EMPTY}.get(block, CLOCK)


def main(folder, *options):
    from PIL import Image, ImageDraw
    target = Path(options[0]) if options and "=" not in options[0] else ROOT / "docs/area.png"
    moved = {name.replace("_", " "): tuple(map(float, at.split(","))) for name, at in (o.split("=") for o in options if "=" in o)}
    size, blocks = sizes(), blocks_of(next(Path(folder, "nl").glob("*.v")).read_text())
    text = next(Path(folder, "def").glob("*.def")).read_text()
    W, H = (int(v) / 1000 for v in re.search(r"DIEAREA \( 0 0 \) \( (\d+) (\d+) \)", text).groups())
    place = {m[1].replace("\\", ""): (m[2], int(m[3]) / 1000, int(m[4]) / 1000)
             for m in re.finditer(r"^\s*- (\S+) (\S+) .*?(?:PLACED|FIXED) \( (\d+) (\d+) \) \w+", text, re.M)}  # fmt: skip
    if {k: v[0] for k, v in place.items()} != {k: v[0] for k, v in blocks.items()}:
        sys.exit("the DEF and the netlist are not of the same layout")

    colours = [EMPTY, *VOICE, *MATCHER, THREADS, HOST, MEMORY, CLOCK]
    zoom, step = 2, 10                                                    # pixels for a micrometre, micrometres for a field of the density
    image = Image.new("P", (round(W * zoom), round(H * zoom)), 0)
    image.putpalette([int(c[i:i + 2], 16) for c in colours for i in (1, 3, 5)])
    pen, share, dense = ImageDraw.Draw(image), defaultdict(float), defaultdict(lambda: defaultdict(float))
    for name, (cell, x, y) in place.items():
        block, (w, h) = blocks[name][1], size[cell]
        if block == "fill":
            continue
        share["before a memory" if block == "memory" and not cell.startswith("RM_") else block.rstrip("0123")] += w * h
        pen.rectangle([round(x * zoom), round((H - y - h) * zoom), round((x + w) * zoom) - 1, round((H - y) * zoom) - 1], fill=colours.index(colour(block)))
        label = f"Voice {block[-1]}" if block[-1].isdigit() else {"threads": "Threads", "host": "Host"}.get(block)
        dense[label][int(x / step), int((H - y) / step)] += w * h
    print(f"| Part | Share of {W:.2f} by {H:.2f} um |\n|---|---|")
    for title, names in SHARES:
        print(f"| {title} | {100 * sum(share[n] for n in names) / (W * H):.1f} % |")
    print(f"| Empty, or filler | {100 - 100 * sum(share.values()) / (W * H):.1f} % |")
    assert set(share) <= {n for _, names in SHARES for n in names}, set(share)

    buffer = io.BytesIO()
    image.save(buffer, "PNG", optimize=True, bits=4)
    K, X, Y = 544 / W, 8, 30
    out = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 560 321"><style>text{font:13px Helvetica,Arial,sans-serif;fill:#444}.t{font-weight:600;fill:#111}'
           ".l{font-weight:600;font-size:15px;fill:#111;text-anchor:middle}.m{font-weight:600;fill:#fff;text-anchor:middle}.n{font-size:12px;fill:#fff;text-anchor:middle}</style>"
           f'<rect width="560" height="321" fill="#fff"/><text class="t" x="{X}" y="17">The 8x4 tiles, {W / 1000:.2f} by {H / 1000:.2f} mm, every cell where it was placed</text>'
           f'<image x="{X}" y="{Y}" width="544" height="{H * K:.1f}" href="data:image/png;base64,{base64.b64encode(buffer.getvalue()).decode()}"/>'
           f'<rect x="{X}" y="{Y}" width="544" height="{H * K:.1f}" fill="none" stroke="#444"/>']  # fmt: skip
    for label, fields in sorted((k, v) for k, v in dense.items() if k):
        if label not in moved:
            total = lambda a, b: sum(fields.get((a + i, b + j), 0) for i in range(-9, 10) for j in range(-9, 10))  # noqa: B023, E731
            best = max(((a, b) for a in range(12, int(W / step) - 11, 2) for b in range(5, int(H / step) - 4, 2)), key=lambda at: total(*at))
            moved[label] = best[0] * step, best[1] * step
        x, y = moved[label]
        print(f"{label.replace(' ', '_')}={x:.0f},{y:.0f}")
        x, y, w = X + x * K, Y + y * K, 8.6 * len(label) + 12
        out.append(f'<rect x="{x - w / 2:.1f}" y="{y - 11:.1f}" width="{w:.1f}" height="22" rx="4" fill="#fff" stroke="#444"/><text class="l" x="{x:.1f}" y="{y + 5.3:.1f}">{label}</text>')
    for name, title, words in (("data_memory.sram", "Data", 1024), ("program_memory.sram", "Program", 512)):
        cell, x, y = place[name]
        x, y = X + (x + size[cell][0] / 2) * K, Y + (H - y - size[cell][1] / 2) * K
        out += [f'<text class="{c}" x="{x:.1f}" y="{y + dy}">{s}</text>' for c, dy, s in (("m", -11, title), ("m", 6, "memory"), ("n", 23, f"{words} words"))]
    for y, row in ((283, ((8, VOICE, "Voices"), (106, MATCHER, "Their matchers"), (261, (THREADS,), "Threads"), (364, (HOST,), "Host port and pins"))),
                   (310, ((8, (MEMORY,), "Memories"), (106, (CLOCK,), "Clock tree and buffers"), (306, (EMPTY,), "Empty, or filler")))):  # fmt: skip
        for x, fills, title in row:
            out += [f'<rect x="{x + 10 * i}" y="{y - 11}" width="{20 // len(fills)}" height="13" fill="{c}"/>' for i, c in enumerate(fills)]
            out.append(f'<rect x="{x}" y="{y - 11}" width="20" height="13" fill="none" stroke="#444"/><text x="{x + 27}" y="{y}">{title}</text>')
    drawn = subprocess.run(["rsvg-convert", "-w", "1796"], input=("".join(out) + "</svg>").encode(), stdout=subprocess.PIPE, check=True).stdout
    Image.open(io.BytesIO(drawn)).convert("RGB").quantize(64).save(target, optimize=True)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(*sys.argv[1:])
