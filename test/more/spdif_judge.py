# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""48 kHz consumer PCM at the input of a coax or optical line driver.
wave(frames, status=STATUS, ppm=0, jitter=lambda: 0, invert=False, spoil=None).
read(edges, status=STATUS) -> list of (left, right) unsigned 24-bit slot words.
Start on B. Include an end sample at the next frame boundary (either level).
status = two 192-bit integers, first C bit at bit 0, repeated each block.
spoil = zero-based subframe to flip parity. Faster for positive ppm.
Edges are (ps, level), jitter() adds ps. V and U zero. Left-align shorter PCM.
"""

from standards import Wrong, need

# Public references in place of IEC 60958-1 and -3:
# https://www.epanorama.net/documents/audio/spdif.html (coding, preamble
# table, subframe layout, 192 frames per block, AES/EBU jitter discussion).
# Linux include/sound/asoundef.h, IEC958_AES0_CON and IEC958_AES3_CON:
# byte 3 = 02 for 48 kHz, level II (+/-1000 ppm), general category.
STATUS = (2 << 24, 2 << 24)
PRE = {"B": "11101000", "M": "11100010", "W": "11100100"}
UI = 1e12 / (48_000 * 2 * 32 * 2)
# Digital timing screen only. Use the public article's 40 ns peak-to-peak
# example about the recovered clock, not a filtered IEC jitter measurement.
PEAK_TO_PEAK = 40_000


def wave(frames, status=STATUS, ppm=0, jitter=lambda: 0, invert=False, spoil=None):
    cells = []
    level = int(invert)
    for n, (left, right) in enumerate(frames):
        for ch, sample in enumerate((left, right)):
            need(0 <= sample < 1 << 24, "sample outside 24 bits")
            kind = "W" if ch else "M" if n % 192 else "B"
            cells.extend(int(c) ^ level for c in PRE[kind])
            # Each preamble ends at the level just before it.
            c = status[ch] >> (n % 192) & 1
            word = sample | c << 26
            parity = bin(word).count("1") % 2 ^ (spoil == 2 * n + ch)
            for k in range(28):
                level ^= 1
                cells.append(level)
                level ^= (word | parity << 27) >> k & 1
                cells.append(level)
    need(cells, "empty S/PDIF stream")
    unit = UI / (1 + ppm / 1e6)
    edges = [(round(k * unit + (jitter() if k else 0)), bit) for k, bit in enumerate(cells)
             if not k or bit != cells[k - 1]]
    return edges + [(round(len(cells) * unit), level)]


def read(edges, status=STATUS):
    need(len(edges) >= 2, "no complete S/PDIF frame")
    cells, positions = [], []
    for i, ((a, level), (b, next_level)) in enumerate(zip(edges, edges[1:])):
        need(level in (0, 1) and next_level in (0, 1), "nonbinary S/PDIF level")
        need(level != next_level or i == len(edges) - 2, "repeated S/PDIF edge")
        count = round((b - a) / UI)
        need(1 <= count <= 3, f"impossible S/PDIF run of {b - a} ps")
        positions.append(len(cells))
        cells.extend([level] * count)
    need(len(cells) % 128 == 0, "partial stereo frame")
    start = edges[0][0]
    elapsed = edges[-1][0] - start
    for ch in status:
        need(ch & 3 == 0 and (ch >> 24) & 0x8F == 2, "expected consumer PCM at 48 kHz")
        accuracy = (ch >> 28) & 3
        need(accuracy in (0, 1), "expected a fixed sample rate")
        error = (1000, 50)[accuracy] / 1e6
        ideal = UI * len(cells)
        need(ideal / (1 + error) - 1 <= elapsed <= ideal / (1 - error) + 1, "wrong sample rate")
    unit = elapsed / len(cells)
    offsets = [t - start - k * unit for (t, _), k in zip(edges, positions)]
    need(max(offsets) - min(offsets) <= PEAK_TO_PEAK + 2, "excess S/PDIF edge jitter")

    samples = []
    for i in range(0, len(cells), 64):
        n, ch = divmod(i // 64, 2)
        kind = "W" if ch else "M" if n % 192 else "B"
        before = cells[i - 1] if i else 1 - cells[0]
        need("".join(str(c ^ before) for c in cells[i:i + 8]) == PRE[kind],
             f"expected preamble {kind} in frame {n}")
        bits = []
        for j in range(i + 8, i + 64, 2):
            need(cells[j] != cells[j - 1], f"missing biphase boundary at cell {j}")
            bits.append(cells[j] ^ cells[j + 1])
        need(sum(bits) % 2 == 0, f"bad parity in frame {n} channel {ch}")
        need(bits[24:26] == [0, 0], "expected valid PCM and no user data")
        need(bits[26] == (status[ch] >> (n % 192) & 1), f"wrong status in frame {n} channel {ch}")
        samples.append(sum(bit << k for k, bit in enumerate(bits[:24])))
    return list(zip(samples[::2], samples[1::2]))
