// Copyright (c) 2026 The Letterpress authors
// SPDX-License-Identifier: Apache-2.0
// Checks the chip of the page without a browser: node web/test.mjs, after web/build.sh.
import assert from "node:assert"
import { readFileSync } from "node:fs"
import { Chip, PLAIN, study, voiceWords } from "./chip.mjs"
import { PRESETS } from "./presets.mjs"

const built = new URL("../build/web/", import.meta.url)
const programs = JSON.parse(readFileSync(new URL("programs.json", built), "utf8").split("\n").find(l => l[0] === "{"))
for (const { length, letters, set, words } of programs.check)
  assert.deepEqual(voiceWords(length, letters, PLAIN, set), words)      // the same words as tools/alphabet.py

const chip = await Chip.from(readFileSync(new URL("chip.wasm", built)))
const text = [..."Jane Street, 1440 Broadway"].map(c => c.charCodeAt(0)).concat(0, 255, 85, 170)
const ask = (preset, more = {}) => chip.speak(text, { ...preset, programs, ...more })
for (const preset of PRESETS) {
  const t = performance.now()
  const r = ask(preset)
  console.log(preset.name.padEnd(26), "differ by", r.known.gap, "hunt", r.hunt, "early", r.known.early, r.answers.map(a => a.lost ? "#" : String.fromCharCode(a.got)).join("").slice(0, 26), Math.round(performance.now() - t), "ms", r.clocks)
  assert.equal(r.alive, 0x4c50)
  assert.deepEqual(r.answers.map(a => a.got), text, preset.name)
  assert(r.answers.every(a => !a.lost && a.wear === 0), preset.name)
}
// The page promises that the chip takes the wrong ticks that the drawings allow, and no more.
let fooled = 0, bytes = 0
const share = r => r.answers.filter((a, k) => a.got === text[k] && !a.lost).length / text.length
for (const preset of PRESETS) {
  const row = [["edges 1/8", { shake: 1 }], ["edges 3/8", { shake: 3 }], ["off 1%", { off: 0.01 }], ["off 2%", { off: 0.02 }], ["off -2%", { off: -0.02 }], ["hits 1%", { hits: 0.01 }], ["hits 3%", { hits: 0.03 }], ["hits 10%", { hits: 0.1 }]]
  console.log(preset.name.padEnd(30), row.map(([n, o]) => n + " " + Math.round(100 * share(ask(preset, o)))).join("  "))
  for (let seed = 1; seed <= 40; seed++) {
    const r = ask(preset, { hits: 0.05, shake: 2, off: 0.005, seed })
    // In every preset a zero and a one differ in more ticks than a letter may have wrong, so a
    // byte is right or refused. It may be wrong only if the start was taken one letter too late.
    fooled += r.answers.filter(a => !a.lost && a.got !== a.sent).length
    bytes += r.answers.length
  }
}
console.log(`${fooled} of ${bytes} damaged bytes arrived wrong without being refused`)
