// Copyright (c) 2026 The Letterpress authors
// SPDX-License-Identifier: Apache-2.0
// The two alphabets of docs/ARTICLE.md on the same bad wire, for many throws of the dice: node web/dice.mjs [throws]
// It runs the chip that docs/play.html holds, and throws as the page does: the first throw is the one that the page shows.
import { readFileSync } from "node:fs"
import { Chip, distance } from "./chip.mjs"
import { PRESETS } from "./presets.mjs"

const page = readFileSync(new URL("../docs/play.html", import.meta.url), "utf8")
const part = id => page.match(new RegExp(`id="${id}">([\\s\\S]*?)</script>`))[1]
const programs = JSON.parse(part("programs"))
const chip = await Chip.from(Buffer.from(part("wasm"), "base64"))
const bytes = [...new TextEncoder().encode("Hello, Jane Street")], throws = +(process.argv[2] ?? 200)

const alphabets = {
  "Manchester, as 10BASE-T": PRESETS[1].letters,
  // what "Look for a stronger alphabet" makes of it
  "Found by the page": [["000001", "001000"], ["101111", "111101"], ["111010", "000110"], ["000000", "111111"]],
}
console.log(`"Hello, Jane Street", 5 of 100 ticks wrong, ${throws} throws`)
for (const [name, letters] of Object.entries(alphabets)) {
  let seed = 7, right = 0, lost = 0, wrong = 0, whole = 0
  for (let k = 0; k < throws; k++) {
    const { answers } = chip.speak(bytes, { letters, length: 6, programs, hits: 0.05, seed })
    const good = answers.filter(a => !a.lost && a.got === a.sent).length, refused = answers.filter(a => a.lost).length
    right += good; lost += refused; wrong += answers.length - good - refused; whole += good === answers.length
    seed = seed * 7 + 5 & 0xffff                         // as the button "Another throw of the dice"
  }
  console.log(`${name.padEnd(24)} 0 and 1 differ in ${distance(letters[0], letters[1], 6)} ticks. ${right} of ${throws * bytes.length} bytes right, ${lost} refused, ${wrong} accepted but wrong. ${whole} throws without a loss`)
}
