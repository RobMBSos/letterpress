# Letterpress reference model

Run from the repository root with Python 3.9 or later. No packages are needed.

```sh
python3 -B -m unittest discover -s model -v
python3 -B model/random_programs.py 42 --clocks 4096
```

The generator prints one JSON object. Use the same JSON on both targets.
Program and data are full arrays of unsigned 16-bit words. Starts are word
addresses in thread order. Changes are pairs of zero-based clock number
and external P8 through P12 levels in their actual bit positions. Hold each
value until the next change. Loop P0 through P7 back with pull-ups. Load
both memories before setting all four run bits together. Stop at the clock
limit even if a thread is waiting. The limit includes the configuration loader.

Here is a complete replay from standard input.

```sh
python3 -B model/random_programs.py 42 --clocks 4096 | python3 -B -c '
import json, sys
from model.letterpress import Letterpress
case = json.load(sys.stdin)
m = Letterpress()
m.program[:] = case["program"]
m.data[:] = case["data"]
for i, addr in enumerate(case["starts"]):
    m.write(3, 4+i, addr)
m.run(15)
changes = dict(case["changes"])
external = 0
for clock in range(case["clocks"]):
    external = changes.get(clock, external)
    levels, driven = m.step(external | (m.levels & 255))
print(m.clocks, [t.pc for t in m.threads], levels, driven)
'
```

## Eight memories

`memories.py` runs the program of eight I2C memories (`tools/taught.py`) on the model, against a
controller that moves the two wires clock by clock. The second command makes one bit of the program
wrong, for every bit in turn, and counts how many of these programs the test catches. It takes a few
minutes on all cores.

```sh
python3 -B model/memories.py 5
python3 -B model/memories.py damage
```

## The pins of the chip, again

`replay.py` gives the model the input pins of a run of the chip, clock by clock, and compares the
output pins, every word that the host read and every letter that was judged. `web/five.mjs` records
such runs from the chip in `docs/play.html`. `tools/five.sh` does both and writes a report.

```sh
tools/five.sh 4
python3 -B model/replay.py build/five/4 spoiled
```

The model's own host port takes a word in the clock of its last bit. The replay puts a host port in
front of it that follows `src/host.sv`. While it listens it also notes, for every letter, how far
the second nearest drawing was. The chip does not have that number.

## Clock interface

* Call `step(pins, ui=4)` once per clock. Supply resolved physical inputs
  before the clock. Bit n represents Pn. P13 always reads high. The tuple
  returned gives levels and drive enables after that clock. Released levels
  are represented by ones. Connect peers using both previous outputs before
  stepping either model. Resolve pull-downs and contention outside the model.
* `inputs` is the two-clock delayed sample. `levels` and `driven` are the
  last output tuple. The optional ui argument carries only SPI clock, MOSI
  and active-low select in bits 0 through 2. Read `miso` and `irq` separately.
* `read(space, address)` and `write(space, address, word)` perform immediate
  host operations between clocks, bypassing SPI framing and data arbitration.
  `threads[i].voice.configure(k, value)` updates a configuration word and
  invalidates cached patterns. Use it for changes after initialization.
* Timing assumptions are at the top of letterpress.py. Queue and result
  delays are additional clocks. The default order is slot, voices, host.
  QUEUE_DELAY, HEAR_DELAY, SAID_DELAY and RESULT_DELAY were measured on the
  chip with replay.py. The manual did not give them when the model was written.

## Scope

The model follows draft 1 of the ISA. See [QUESTIONS.md](QUESTIONS.md) for
choices that could change comparisons. The tests use the example programs
unchanged, with two model instances on the same clock. They check UART,
a 60-byte Ethernet frame and its FCS, a stuffed USB exchange with CRC16,
and a stretched I2C read. They also exercise instructions and boundary cases.

This is a digital functional model. It does not cover electrical behavior,
metastability, timing closure, undefined opcodes, arbitrary live configuration
changes or exact host SPI setup and hold timing. SPI contention and reset
defaults are provisional. The generated cases stress the voice through
structured programs. They do not exhaust the ISA or prove protocol compliance.
No comparison with hardware is included: the chip of replay.py is the RTL.
