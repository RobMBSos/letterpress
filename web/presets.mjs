// Copyright (c) 2026 The Letterpress authors
// SPDX-License-Identifier: Apache-2.0
// Four letters each: zero, one, start and rest. Wire A, then wire B, in the order of time.
export const PRESETS = [
  { name: "UART", length: 8, letters: [["00000000", "xxxxxxxx"], ["11111111", "xxxxxxxx"], ["00000000", "xxxxxxxx"], ["11111111", "xxxxxxxx"]],
    about: "One wire. A start bit is a zero, the rest is a one." },
  { name: "Manchester, as 10BASE-T", length: 6, letters: [["111000", "000111"], ["000111", "111000"], ["111111", "000000"], ["000000", "111111"]],
    about: "Two wires that mirror each other. The edge in the middle is the bit. The flat start is ours, 6 ticks away from both bits. Real 10BASE-T has no such letter." },
  { name: "Pulse width, as an LED strip", length: 12, letters: [["111000000000", "xxxxxxxxxxxx"], ["111111111000", "xxxxxxxxxxxx"], ["000111000111", "xxxxxxxxxxxx"], ["000000000000", "xxxxxxxxxxxx"]],
    about: "Every bit starts with an edge up. How long the wire stays up is the bit." },
  { name: "Two tones", length: 16, letters: [["1100110011001100", "xxxxxxxxxxxxxxxx"], ["1111000011110000", "xxxxxxxxxxxxxxxx"], ["1111111111111111", "xxxxxxxxxxxxxxxx"], ["0000000000000000", "xxxxxxxxxxxxxxxx"]],
    about: "A fast tone is a zero and a slow one is a one, like an old modem." },
]
