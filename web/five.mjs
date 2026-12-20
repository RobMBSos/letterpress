// Copyright (c) 2026 The Letterpress authors
// SPDX-License-Identifier: Apache-2.0
//
// The chip's half of tools/five.sh. It takes the chip out of docs/play.html, which is the Verilog of
// src/ made by web/build.sh, draws an alphabet from a seed, and lets the chip say bytes with it and
// hear them back: once on clean wires and once on spoiled ones. Every pin of every clock goes to a
// file, so that model/replay.py can give the same pins to the model.
//
//     node web/five.mjs <seed> <folder>
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs"
import { Chip, distance, study } from "./chip.mjs"

const [seed = "1", folder = "build/five"] = process.argv.slice(2)
const page = readFileSync(new URL("../docs/play.html", import.meta.url), "utf8")
const part = id => page.match(new RegExp(`id="${id}">([\\s\\S]*?)</script>`))[1]
const programs = JSON.parse(part("programs"))
const chip = await Chip.from(Buffer.from(part("wasm"), "base64"))

// A source of numbers that gives the same ones on every computer: xorshift, started from the seed.
let state = 0
for (const c of String(seed)) state = Math.imul(state ^ c.charCodeAt(0), 0x9e3779b1) >>> 0
state ||= 1
const dice = n => {
  state ^= state << 13; state >>>= 0
  state ^= state >>> 17
  state ^= state << 5; state >>>= 0
  return state % n
}

// An alphabet that nobody chose, drawn as the sealed round draws (test/drawn.py): a letter is 2 to 4
// cells, a cell is one level that lasts 4 to 8 ticks, on one wire or on two. The chip hears with the
// same drawing, less the first tick of every cell, and the last one too if three are left: an edge
// may fall there (docs/ISA.md, section 6). The rules are about the drawing alone, and a draw that
// breaks one is thrown away whole:
//   zero, one, start and the wire at rest are four different drawings,
//   zero and one have an edge inside, for the ear to follow,
//   a frame begins with an edge,
//   and the start letter is found only when it has arrived whole: to see it two ticks early or more,
//   the chip would have to take more wrong ticks than a letter may have, and one more.
const SHAPES = [[2, 4], [2, 5], [2, 6], [2, 8], [3, 4], [3, 5], [4, 4]], CLOCKS = [6, 8, 10, 12, 16]
function draw() {
  for (let tries = 1; ; tries++) {
    const [cells, ticks] = SHAPES[dice(SHAPES.length)], clocks = CLOCKS[dice(CLOCKS.length)], two = dice(2)
    const length = cells * ticks
    const cell = () => Array.from({ length: cells }, () => dice(2)).join("")
    const flat = () => String(dice(2)).repeat(cells)
    const cut = [[cell(), cell()], [cell(), cell()], [cell(), cell()], [flat(), flat()]]
    const compared = t => t >= 1 && t < Math.max(4, ticks - 1)
    const wide = (p, ear) => [...p].map(c => Array.from({ length: ticks }, (_, t) => !ear || compared(t) ? c : "x").join("")).join("")
    const both = ear => cut.map(([a, b]) => [wide(a, ear), two ? wide(b, ear) : "x".repeat(length)])
    const letters = both(false), ears = both(true)
    const key = k => two ? cut[k].join() : cut[k][0]
    const edge = k => (two ? cut[k] : [cut[k][0]]).some(p => p.includes("01") || p.includes("10"))
    const apart = (a, b) => distance(ears[a], ears[b], length)
    const gap = Math.min(apart(0, 1), apart(0, 2), apart(1, 2)), most = gap - 1 >> 1
    // The start letter slides in after the rest. How many of its compared ticks are wrong before it is whole?
    const stream = [0, 1].map(w => letters[3][w].repeat(3) + letters[2][w])
    let early = 32
    for (let shift = 2; shift < length; shift++) {
      let wrong = 0
      for (const w of [0, 1]) for (let t = 0; t < length; t++) {
        const want = ears[2][w][t], seen = stream[w][2 * length + t + length - shift]
        wrong += want !== "x" && seen !== "x" && want !== seen
      }
      early = Math.min(early, wrong)
    }
    if (new Set([0, 1, 2, 3].map(key)).size === 4 && edge(0) && edge(1) && key(2)[0] !== key(3)[0] && early >= most + 2)
      return { length, clocks, cells, ticks, wires: two + 1, letters, ears, most, hunt: most, tries, gap, early }
  }
}

const code = draw()
const bytes = n => Array.from({ length: n }, () => dice(256))
mkdirSync(folder, { recursive: true })
const runs = []
// The chip hears its own two wires. Between its pins every edge may come late and a tick may turn over.
// The board keeps two million clocks of a run, and a byte takes about three frames with its answer.
const fit = Math.min(600, Math.floor(1.9e6 / (3.2 * 12 * code.length * code.clocks)))
const shake = Math.max(1, code.clocks >> 3)
const plans = [
  { name: "clean", count: 64 },
  { name: "spoiled", count: fit, hits: 0.01, shake, off: 0.005, seed: 1 + dice(1 << 30) },
  { name: "rough", count: fit >> 1, hits: 0.04, shake, off: 0.005, seed: 1 + dice(1 << 30) },
]
for (const { name, count, ...harm } of plans) {
  const sent = bytes(count)
  const r = chip.speak(sent, { ...code, programs, ...harm })
  const n = chip.c.now()
  const memory = new Uint8Array(chip.c.memory.buffer)
  writeFileSync(`${folder}/${name}.in`, memory.slice(chip.c.pin_tape(0), chip.c.pin_tape(0) + n))
  writeFileSync(`${folder}/${name}.out`, memory.slice(chip.c.pin_tape(1), chip.c.pin_tape(1) + n))
  runs.push({ name, clocks: n, harm, alive: r.alive, hunt: r.hunt, most: r.most,
    answers: r.answers.map(a => ({ sent: a.sent, got: a.got, lost: a.lost, wear: a.wear, from: a.from, to: a.to, marks: a.marks })),
    marks: chip.marks(0, chip.c.heard()) })
}
// A frame of 10BASE-T, if tools/frame.py left one: its own program and drawings, on clean wires.
if (existsSync(`${folder}/frame.json`)) {
  const frame = JSON.parse(readFileSync(`${folder}/frame.json`, "utf8"))
  chip.c.power_up()
  chip.write(0, 0, frame.program)
  for (const [at, words] of frame.data) chip.write(1, at, words)
  chip.write(3, 4, [frame.start])
  chip.write(3, 0, [1])
  while (!(chip.read(3, 1)[0] >> 8 & 1) && chip.c.now() < 400000) chip.c.run(64)     // the program gives a word when it has finished
  chip.c.run(200)
  const n = chip.c.now(), memory = new Uint8Array(chip.c.memory.buffer)
  writeFileSync(`${folder}/frame.in`, memory.slice(chip.c.pin_tape(0), chip.c.pin_tape(0) + n))
  writeFileSync(`${folder}/frame.out`, memory.slice(chip.c.pin_tape(1), chip.c.pin_tape(1) + n))
  // The turns of the threads: four threads started in one word, and two words for the first one, each at
  // every one of the four clocks of a turn. Their pins show in which clock an instruction ran.
  for (let phase = 0; frame.turns && phase < 4; phase++) {
    chip.c.power_up()
    chip.write(0, 0, frame.turns.program)
    chip.write(1, 0, frame.data[0][1])
    chip.write(3, 4, frame.turns.starts)
    chip.c.run(phase)
    chip.write(3, 0, [15])
    chip.c.run(1200 + phase)
    chip.write(2, 0, [1])
    chip.c.run(100 + phase)
    chip.write(2, 0, [1])
    chip.c.run(200)
    const n = chip.c.now(), memory = new Uint8Array(chip.c.memory.buffer)
    writeFileSync(`${folder}/turn${phase}.in`, memory.slice(chip.c.pin_tape(0), chip.c.pin_tape(0) + n))
    writeFileSync(`${folder}/turn${phase}.out`, memory.slice(chip.c.pin_tape(1), chip.c.pin_tape(1) + n))
  }
}
writeFileSync(`${folder}/run.json`, JSON.stringify({ seed: String(seed), code, programs: { send: programs.send, hear: programs.hear }, runs }))
console.log(JSON.stringify({ seed: String(seed), code, runs: runs.map(r => ({ name: r.name, clocks: r.clocks, bytes: r.answers.length,
  right: r.answers.filter(a => !a.lost && a.got === a.sent).length, refused: r.answers.filter(a => a.lost).length,
  wrong: r.answers.filter(a => !a.lost && a.got !== a.sent).length })) }))
