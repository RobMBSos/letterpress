// Copyright (c) 2026 The Letterpress authors
// SPDX-License-Identifier: Apache-2.0
//
// Drives the chip in the page through its SPI port, as the RP2350 of the demo board would.
// The first half turns drawings into configuration words, like tools/alphabet.py.

export const LEVELS = { "0": 0, "1": 1, x: 2, w: 3 }
const NONE = 15, PROGRAM = 0, DATA = 1, MAILBOX = 2, CONTROL = 3
export const PLAIN = [[0, 0, 1, 0, 1]]
const SOURCES = ["rate", "rise", "fall", "both"]

const padded = (drawing, length) => drawing.padEnd(length, drawing.at(-1))

// Four words for one letter: two bits for each tick, the last tick lowest, wire A first.
export function letterWords(drawing, length) {
  const words = []
  for (const wire of drawing) {
    const ticks = [...padded(wire, length)].map(c => LEVELS[c])
    const codes = [...Array(16 - length).fill(2), ...ticks]      // first tick of 16 at the top
    const word = part => part.reduce((sum, code) => sum * 4 + code, 0)
    words.push(word(codes.slice(8)), word(codes.slice(0, 8)))
  }
  return words
}

export function voiceWords(length, letters, table, o = {}) {
  o = { rate: 0, most: 1, track: true, drain: [false, false], ticks: "rate", msb: false, crc_inv: false,
    say: [NONE, NONE], hear: [NONE, NONE], lag: 3, tick_pin: 0, mask: 0xffffffff, mute: [], calm: 0, ...o }
  const m = Array(59).fill(0)
  for (let i = 0; i < 8; i++) letterWords(letters[i] || letters[0], length).forEach((w, k) => { m[4 * i + k] = w })
  table.forEach(([l0, n0, l1, n1, take], s) => { m[32 + s] = take << 14 | n1 << 10 | l1 << 7 | n0 << 3 | l0 })
  m[48] = o.rate
  m[49] = length - 1 | o.most << 4 | o.track << 8 | o.drain[0] << 9 | o.drain[1] << 10
    | SOURCES.indexOf(o.ticks) << 11 | o.msb << 13 | o.crc_inv << 14
  m[50] = o.say[0] | o.say[1] << 4 | o.hear[0] << 8 | o.hear[1] << 12
  m[53] = o.tick_pin | o.lag << 4
  m[56] = o.mask & 0xffff
  m[57] = o.mask >>> 16
  m[58] = letters.reduce((sum, d, i) => d && !o.mute.includes(i) ? sum | 1 << i : sum, 0) | o.calm << 8
  return m
}

// Ticks in which the second letter must differ when the first one arrives as drawn.
export function distance(p, q, length) {
  let count = 0
  for (const wire of [0, 1]) {
    const [a, b] = [padded(p[wire], length), padded(q[wire], length)]
    for (let k = 0; k < length; k++) count += a[k] < "2" && b[k] < "2" && a[k] !== b[k]
  }
  return count
}

const same = (p, q, length) => [0, 1].every(w => padded(p[w], length) === padded(q[w], length))

// What can be known about an alphabet before anything is sent. Letters: 0, 1, start, rest.
export function study(letters, length) {
  const heard = [0, 1]
  if (![0, 1].some(k => same(letters[k], letters[2], length))) heard.push(2)
  let gap = 32, pair = [0, 1]
  for (const a of heard) for (const b of heard) if (a < b) {
    const d = Math.min(distance(letters[a], letters[b], length), distance(letters[b], letters[a], length))
    if (d < gap) { gap = d; pair = [a, b] }
  }
  const most = Math.max(0, Math.min(15, Math.ceil(gap / 2) - 1))
  // Would the chip find the start letter before it has arrived? Slide it in after the rest.
  const level = c => c === "0" ? 0 : 1                 // a released output of the chip reads high
  const stream = [0, 1].map(w => [...padded(letters[3][w], length).repeat(3), ...padded(letters[2][w], length)].map(level))
  const wrong = (letter, end) => {
    let n = 0
    for (const w of [0, 1]) [...padded(letter[w], length)].forEach((c, k) => {
      const seen = stream[w][end - length + 1 + k]
      n += c < "2" && level(c) !== seen
    })
    return n
  }
  const last = 4 * length - 1
  let early = 32
  for (let end = last - 2 * length; end < last - 1; end++) early = Math.min(early, wrong(letters[2], end))
  const mask = [0, 1, 2].reduce((sum, k) => k === 2 || same(letters[k], letters[2], length) ? sum | 1 << k : sum, 0)
  return { gap, pair, most, early, hunt: Math.max(0, Math.min(most, early - 1)), mask, heard }
}

export class Chip {
  static async from(bytes) {
    const chip = new Chip()
    const stub = new Proxy({}, { get: (_, name) => name === "proc_exit" ? () => { throw Error("the chip stopped") } : () => 0 })
    const { instance } = await WebAssembly.instantiate(bytes, { wasi_snapshot_preview1: stub, env: stub })
    chip.c = instance.exports
    chip.c._initialize?.()
    return chip
  }
  transfer(words) {
    this.c.chip_select(1)
    const back = words.map(w => this.c.word(w))
    this.c.chip_select(0)
    return back
  }
  write(space, address, words) { this.transfer([space << 14 | address, ...words]) }
  read(space, address, count = 1) { return this.transfer([space << 14 | 1 << 13 | address, ...Array(count + 1).fill(0)]).slice(2) }

  // Loads both programs and both alphabets, then sends the bytes. One answer for each byte.
  // ears: the drawings to hear with, if they are not the ones to say: x in them is a tick that is not compared.
  speak(bytes, { letters, length, programs, clocks = 8, off = 0, hits = 0, shake = 0, seed = 1, most, hunt, ears = letters }) {
    const known = study(letters, length)
    most ??= known.most
    hunt ??= known.hunt
    const base = Math.round(65536 / clocks), pins = [8, 9], mute = known.heard.includes(2) ? [3] : [2, 3]
    const said = voiceWords(length, letters, PLAIN, { rate: Math.round(base * (1 + off)), most, say: pins, mute })
    const heard = voiceWords(length, ears, PLAIN, { rate: base, most, hear: pins, mute })
    const code = [...programs.code]
    code[programs.hunt] = 3 << 12 | known.mask << 4 | hunt
    const wait = Math.ceil(length * clocks / 16)
    code[programs.letter] |= wait & 255
    code[programs.letter + 1] |= wait >> 8
    const c = this.c
    c.power_up()
    const alive = this.read(CONTROL, 12)[0]
    this.write(PROGRAM, 0, code)
    this.write(DATA, 0, said)
    this.write(DATA, 64, heard)
    this.write(CONTROL, 4, [programs.send, programs.hear])
    this.write(CONTROL, 0, [3])
    // Before the first rest the released wires may look like a letter. Wait for that to pass.
    const frame = 12 * length * clocks, answers = []
    c.run(1500)
    for (let quiet = 0; quiet < 2; quiet++) {
      c.run(2 * frame)
      if (this.read(CONTROL, 1)[0] >> 9 & 1) { this.read(MAILBOX, 1); quiet = -1 }
    }
    c.damage(clocks, Math.round(hits * 10000), shake, seed)
    for (const byte of bytes) {
      const from = c.now(), mark = c.heard()
      this.write(MAILBOX, 0, [byte])
      let got = null
      for (;;) {
        const status = this.read(CONTROL, 1)[0]
        if (status >> 9 & 1 && got === null) got = this.read(MAILBOX, 1)[0]
        const over = c.now() - from > frame / 2 && !(status & 1)
        if (over && (got !== null || c.now() - from > 2 * frame)) break
        c.run(16)
      }
      const until = c.now(), seen = c.heard(), lost = got === null || got >> 15 === 1
      // After a damaged byte the chip may have started in the middle of it. The host waits for
      // one byte and throws away what still comes, so that every answer belongs to its byte.
      if (lost || c.heard() - mark > 9) {
        c.run(frame)
        if (this.read(CONTROL, 1)[0] >> 9 & 1) this.read(MAILBOX, 1)
      }
      answers.push({ sent: byte, got: got === null ? null : got & 255, lost,
        wear: got === null ? null : got >> 8 & 63, from, to: until, marks: [mark, seen] })
    }
    return { alive, answers, said, heard, code, known, most, hunt, clocks: c.now() }
  }
  tape(from, to) { return new Uint8Array(this.c.memory.buffer, this.c.tape() + from, to - from) }
  marks(from, to) {
    const all = new Int32Array(this.c.memory.buffer, this.c.letters(), 3 * to), list = []
    for (let k = from; k < to; k++) list.push({ at: all[3 * k], letter: all[3 * k + 1], wrong: all[3 * k + 2] & 63, legal: !!(all[3 * k + 2] & 256), lock: !!(all[3 * k + 2] & 512) })
    return list
  }
}
