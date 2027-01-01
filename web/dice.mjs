// Copyright (c) 2026 The Letterpress authors
// SPDX-License-Identifier: Apache-2.0
// Alphabets on the same bad wire, for many throws of the dice: node web/dice.mjs [throws]. Two are in docs/VERIFICATION.md,
// and two in the video, docs/VIDEO.md: the letters that somebody draws there, and what the page makes of them.
// It runs the chip that docs/play.html holds, and throws as the page does: the first throw is the one that the page shows.
import { readFileSync } from "node:fs"
import assert from "node:assert"
import { Chip, distance, study } from "./chip.mjs"
import { PRESETS } from "./presets.mjs"

const page = readFileSync(new URL("../docs/play.html", import.meta.url), "utf8")
const part = id => page.match(new RegExp(`id="${id}">([\\s\\S]*?)</script>`))[1]
const programs = JSON.parse(part("programs"))
const chip = await Chip.from(Buffer.from(part("wasm"), "base64"))
const bytes = [...new TextEncoder().encode("Hello, Jane Street")], throws = +(process.argv[2] ?? 200)

// The search behind the button "Look for a stronger alphabet", cut out of the page itself.
const search = page.match(/function better\(\) \{\n([\s\S]*?)\n  const after = /)[1]
const better = letters => new Function("letters", "length", "two", "study", search + "\nreturn best")(letters, letters[0][0].length, /[01]/.test(letters[0][1]), study)

// Clicks in the video: tick 1 of letter 0, ticks 3 and 4 of the start, then "Use the second wire", which adds the mirror.
const mirrored = drawing => [drawing, drawing.replace(/./g, tick => 1 - tick)]
const drawn = ["10000000", "11111111", "00110000", "11111111"].map(mirrored)
const alphabets = [
  // name, letters, bytes of 18 that arrive in the first throw
  ["Manchester, with our start", PRESETS[1].letters, 14],
  ["Found by the page", better(PRESETS[1].letters), 18],
  ["Drawn in the video", drawn, 13],
  ["Found from that drawing", better(drawn), 18],
]
console.log(`"Hello, Jane Street", 5 of 100 ticks wrong, ${throws} throws`)
for (const [name, letters, shown] of alphabets) {
  const length = letters[0][0].length
  let seed = 7, right = 0, lost = 0, wrong = 0, whole = 0, first
  for (let k = 0; k < throws; k++) {
    const { answers } = chip.speak(bytes, { letters, length, programs, hits: 0.05, seed })
    const good = answers.filter(a => !a.lost && a.got === a.sent).length, refused = answers.filter(a => a.lost).length
    right += good; lost += refused; wrong += answers.length - good - refused; whole += good === answers.length
    first ??= [good, refused]
    seed = seed * 7 + 5 & 0xffff                         // as the button "Another throw of the dice"
  }
  console.log(`${name.padEnd(26)} 0 and 1 differ in ${distance(letters[0], letters[1], length)} ticks. First throw: ${first[0]} of 18 bytes right, ${first[1]} refused. All: ${right} of ${throws * bytes.length} right, ${lost} refused, ${wrong} accepted but wrong, ${whole} throws without a loss`)
  assert.deepEqual(first, [shown, 18 - shown], "not what the page and the video show")
}
