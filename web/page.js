// Copyright (c) 2026 The Letterpress authors
// SPDX-License-Identifier: Apache-2.0
const $ = id => document.getElementById(id)
const NAMES = ["0", "1", "start", "rest"], CLOCKS = 8
const programs = JSON.parse($("programs").textContent)
const chip = await Chip.from(Uint8Array.from(atob($("wasm").textContent), c => c.charCodeAt(0)))

let length, letters, two, chosen = 0, seed = 7, about = "", result

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`
function teach(set) {
  length = set.length
  letters = set.letters.map(pair => [...pair])
  two = letters.some(pair => /[01]/.test(pair[1]))
  about = set.about
  chosen = 0
  draw()
}
function resize(step) {
  const next = Math.max(2, Math.min(16, length + step))
  letters = letters.map(pair => pair.map(w => next > length ? w + w.at(-1) : w.slice(0, next)))
  length = next
  draw()
}

// ---- the drawings --------------------------------------------------------------------
function draw() {
  $("about").textContent = about
  document.querySelectorAll("#presets button").forEach((b, k) =>
    b.setAttribute("aria-pressed", String(JSON.stringify(PRESETS[k].letters) === JSON.stringify(letters))))
  $("length").textContent = `${length} ticks in each letter`
  $("shorter").disabled = length === 2
  $("longer").disabled = length === 16
  $("wires").setAttribute("aria-pressed", String(two))
  $("sorts").replaceChildren(...letters.map((pair, k) => {
    const card = document.createElement("div"), head = document.createElement("h3"), note = document.createElement("span")
    card.className = "sort"
    note.textContent = ["a bit that is 0", "a bit that is 1", "said once before every byte", "said between bytes, not judged"][k]
    head.append(k < 2 ? `Letter ${NAMES[k]}` : NAMES[k][0].toUpperCase() + NAMES[k].slice(1), note)
    card.append(head)
    for (const w of two ? [0, 1] : [0]) {
      const row = document.createElement("div")
      row.className = "wire"
      ;[...pair[w]].forEach((v, t, all) => {
        const b = document.createElement("button"), before = all[t - 1]
        b.dataset.v = v
        if (before && before < "2" && v < "2" && before !== v) b.className = v === "1" ? "up" : "down"
        b.setAttribute("aria-label", `${NAMES[k]}, wire ${"AB"[w]}, tick ${t + 1}: ${{ 0: "low", 1: "high", x: "released" }[v]}`)
        b.onclick = () => {
          const ticks = [...letters[k][w]]
          ticks[t] = { 0: "1", 1: "x", x: "0" }[v]
          letters[k][w] = ticks.join("")
          about = "Your own alphabet. Nobody planned for it when the chip was made."
          draw()
          $("sorts").children[k].querySelectorAll(".wire")[w].children[t].focus()
        }
        row.append(b)
      })
      card.append(row)
    }
    return card
  }))
  speak()
}

function judge(s) {
  const names = s.pair.map(k => NAMES[k]).join(" and ")
  const box = $("verdict")
  box.className = "verdict"
  if (s.gap === 0) {
    box.classList.add("bad")
    return `The letters ${names} cannot be told apart. Change at least one tick that both of them draw.`
  }
  if (s.early === 0) {
    box.classList.add("bad")
    return "After the rest, the start letter already seems complete before it is. Give it a shape that its own beginning does not have, or change the rest."
  }
  const strong = s.most ? `Every letter survives ${plural(s.most, "wrong tick")}, wherever ${s.most === 1 ? "it falls" : "they fall"}.` : "One wrong tick is enough to break a letter."
  const start = s.hunt < s.most ? ` The start letter takes only ${s.hunt === 0 ? "none" : s.hunt}, because it resembles its own beginning.` : ""
  return `The closest letters are ${names}: they differ in ${plural(s.gap, "tick")}. ${strong}${start}`
}

// ---- the chip ------------------------------------------------------------------------
function speak() {
  const bytes = [...new TextEncoder().encode($("text").value || " ")].slice(0, 60)
  const hits = +$("hits").value / 100, shake = +$("shake").value, off = +$("off").value / 100
  $("hits_o").textContent = hits ? `${+(hits * 100).toFixed(1)} of 100` : "none"
  $("shake_o").textContent = shake ? `up to ${["", "1/8", "1/4", "3/8", "1/2", "5/8", "3/4", "7/8", "1"][shake]} of a tick` : "none"
  $("off_o").textContent = off ? `${off > 0 ? "+" : "−"}${Math.abs(off * 100)} %` : "nothing"
  const began = performance.now()
  result = chip.speak(bytes, { letters, length, programs, clocks: CLOCKS, hits, shake, off, seed })
  const spent = performance.now() - began, { answers, known } = result
  $("alive").textContent = result.alive === 0x4c50
    ? `The chip is awake: control word 12 reads 4c50. This run took it ${(result.clocks / 60).toFixed(0)} µs at 60 MHz, and your computer ${spent.toFixed(0)} ms.`
    : "The chip did not answer."
  $("verdict").textContent = judge(known)
  const good = answers.filter(a => !a.lost && a.got === a.sent).length
  chosen = Math.min(chosen, answers.length - 1)
  const first = answers.findIndex(a => a.lost || a.got !== a.sent)
  $("heard").replaceChildren(...answers.map((a, k) => {
    const b = document.createElement("button"), wear = document.createElement("small"), ok = !a.lost && a.got === a.sent
    b.className = ok ? "" : "wrong"
    b.setAttribute("aria-pressed", String(k === chosen))
    b.append(a.lost ? "?" : a.got > 32 && a.got < 127 ? String.fromCharCode(a.got) : a.got === 32 ? " " : "·", wear)
    wear.textContent = a.lost ? "lost" : `${a.wear} wrong`
    b.onclick = () => { chosen = k; mark(); scope() }
    return b
  }))
  const refused = answers.filter(a => a.lost).length, fooled = answers.length - good - refused
  $("score").textContent = good === answers.length
    ? `All ${answers.length} bytes arrived. The number under each is its wear: the wrong ticks in its worst letter, counted by the chip.`
    : `${good} of ${answers.length} bytes arrived. ${refused ? `The chip refused ${refused}, because a letter looked like none of the drawings. ` : ""}${fooled ? `${fooled} arrived wrong: the damage moved the start or turned one letter into another, and only a check sum would find that. ` : ""}Look at number ${first + 1}.`
  $("changed").textContent = `Gates: none. The chip got 2 times 59 words of drawings and ${programs.code.length} words of program. For another alphabet only the drawings change, and in the command hunt the letter to look for and how many wrong ticks it may have: now ${result.hunt}.`
  $("send").textContent = programs.source.send
  $("hear").textContent = programs.source.hear.replace("hunt 4 1 ", `hunt ${known.mask} ${result.hunt} `)
  $("words").textContent = result.heard.map(w => w.toString(16).padStart(4, "0")).join(" ")
  scope()
}
const mark = () => [...$("heard").children].forEach((b, k) => b.setAttribute("aria-pressed", String(k === chosen)))

// Both wires while one byte passes, and what the chip made of every letter.
function scope() {
  const a = result.answers[chosen], lanes = two ? 2 : 1, X = Math.max(0.85, 7 / length), svg = $("scope")
  const marks = chip.marks(...a.marks)
  const lock = marks.findIndex(m => m.lock)
  const used = lock < 0 ? marks : marks.slice(lock)
  const end = used.length ? Math.max(used.at(-1).at + 2 * CLOCKS, a.from + 12 * length * CLOCKS) : a.to
  const tape = chip.tape(a.from, Math.min(a.to, end)), n = tape.length
  // The chip judges a letter a few clocks after its last tick: two flip-flops at the pins, the matcher, and one tick to see if the next one fits better.
  const DELAY = 6 + CLOCKS, HIGH = 26, ROW = 44, TOP = 60, W = Math.round(n * X) + 24, H = TOP + lanes * ROW + 14
  const parts = []
  for (const m of used) {
    const to = (m.at - DELAY - a.from) * X + 12, wide = length * CLOCKS * X, fine = m.lock || m.legal
    parts.push(`<rect x="${(to - wide + 1).toFixed(1)}" y="8" width="${(wide - 2).toFixed(1)}" height="${H - 16}" rx="4" fill="var(${fine ? "--faint" : "--rose"})"/>`,
      `<text class="n" x="${(to - wide / 2).toFixed(1)}" y="27" text-anchor="middle">${fine ? m.lock ? "start" : NAMES[m.letter] : "?"}</text>`,
      `<text x="${(to - wide / 2).toFixed(1)}" y="44" text-anchor="middle"${m.wrong ? ' style="fill:var(--red)"' : ""}>${m.wrong ? m.wrong + " wrong" : "✓"}</text>`)
  }
  for (let w = 0; w < lanes; w++) {
    const y = TOP + w * ROW
    for (const [shift, colour, width, dash] of [[w, "--line", 2, ""], [w + 2, "--blue", 2, ""]]) {
      let last = tape[0] >> shift & 1, path = `M12 ${last ? y : y + HIGH}`
      for (let k = 1; k <= n; k++) {
        const level = k < n ? tape[k] >> shift & 1 : last, x = (12 + k * X).toFixed(1)
        if (level !== last || k === n) path += `H${x}${level !== last ? `V${level ? y : y + HIGH}` : ""}`
        last = level
      }
      parts.push(`<path d="${path}" fill="none" stroke="var(${colour})" stroke-width="${width}"/>`)
    }
    let bad = ""
    for (let k = 8; k < n; k++) if ((tape[k] >> w + 2 & 1) !== (tape[k - 1] >> w & 1) && (tape[k] >> w + 2 & 1) !== (tape[k - 8] >> w & 1)) bad += `M${(12 + k * X).toFixed(1)} ${tape[k] >> w + 2 & 1 ? y : y + HIGH}h${X.toFixed(2)}`
    parts.push(`<path d="${bad}" fill="none" stroke="var(--red)" stroke-width="4"/>`)
  }
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`)
  svg.setAttribute("width", W)
  svg.setAttribute("height", H)
  svg.innerHTML = parts.join("")
  const sent = a.sent > 32 && a.sent < 127 ? `“${String.fromCharCode(a.sent)}”` : `the byte ${a.sent}`
  $("legend").textContent = `${sent[0].toUpperCase() + sent.slice(1)} on the wire, ${a.sent.toString(2).padStart(8, "0")} with its last bit first. Grey is what the chip said, blue what came back, red where the wire was turned over. Each box is a letter that the chip judged, taken from inside its logic.`
}

// ---- a small search: keep a change if the letters stay further apart -----------------------
function better() {
  const size = set => { const s = study(set, length); return [Math.min(s.most, s.early - 1), s.gap, s.early] }
  const beats = (a, b) => { for (let k = 0; k < a.length; k++) if (a[k] !== b[k]) return a[k] > b[k]; return false }
  let best = letters.map(pair => [...pair]), score = size(best), dice = 1234567 + length
  const roll = n => (dice = Math.imul(dice ^ dice >>> 15, 2246822519) + 2654435769 | 0, (dice >>> 0) % n)
  const before = study(letters, length)
  for (let round = 0; round < 4000; round++) {
    const next = best.map(pair => [...pair])
    for (let k = roll(3); k >= 0; k--) {
      const letter = roll(3), w = two ? roll(2) : 0, ticks = [...next[letter][w]], t = roll(length)
      ticks[t] = ticks[t] === "1" ? "0" : "1"
      next[letter][w] = ticks.join("")
    }
    const s = size(next)
    if (!beats(score, s)) { best = next; score = s }
  }
  const after = study(best, length), apart = set => distance(set[0], set[1], length)
  if (beats(size(best), size(letters))) {
    about = `Found by changing a few ticks at a time and keeping what made the letters more different. Wrong ticks that every letter survives: ${before.most} before, ${after.most} now. Zero and one alone differed in ${apart(letters)} ticks and now differ in ${apart(best)}.`
    letters = best
  } else about = "No stronger alphabet found for this many ticks and wires. More ticks, or the second wire, give more room."
  draw()
}

// ---- controls ---------------------------------------------------------------------------
$("presets").replaceChildren(...PRESETS.map(set => {
  const b = document.createElement("button")
  b.textContent = set.name
  b.onclick = () => teach(set)
  return b
}))
$("shorter").onclick = () => resize(-1)
$("longer").onclick = () => resize(1)
$("wires").onclick = () => {
  two = !two
  letters = letters.map(([a, b]) => [a, !two ? "x".repeat(length) : /[01]/.test(b) ? b : [...a].map(c => ({ 0: "1", 1: "0", x: "x" })[c]).join("")])
  about = two ? "The second wire starts as the mirror of the first. Every tick now counts twice." : about
  draw()
}
$("better").onclick = better
$("again").onclick = () => { seed = seed * 7 + 5 & 0xffff; speak() }
for (const id of ["hits", "shake", "off", "text"]) $(id).oninput = speak
teach(PRESETS[0])
