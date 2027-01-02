# Letterpress

**A protocol chip that you teach an alphabet.** One design, written once, speaks UART, SPI, I2C, USB low speed and 10BASE-T Ethernet. Several run at the same time: UART, SPI and I2C as complete programs, or four small ones. After its first layout it learned 18 more, from CAN, JTAG and SWD to HDMI-CEC, S/PDIF and DMX512. Not one line of its Verilog changed for them.

![The letters of five protocols](docs/alphabets.svg)

Most protocol engines count time: wait so many clocks, look at the wire, decide. Letterpress compares shapes. You draw the letters of a protocol, two wires over up to 16 ticks, and load them. The chip can say them, and it can recognise them in what arrives.

One comparison replaces the sampler of a UART, the decoder of Manchester code, the clock recovery of USB and the bit engine of I2C. It also measures. Every letter comes back with its number of wrong ticks, the **wear**, so the same chip that speaks a protocol says how healthy the wire is.

Made for the [Jane Street protocol emulator competition](https://blog.janestreet.com/protocol-emulator-asic-competition/) on IHP SG13CMOS5L through Tiny Tapeout, 8x4 tiles, 60 MHz.

## Try it

Open [robmbsos.github.io/letterpress/play.html](https://robmbsos.github.io/letterpress/play.html). Without a network, open [docs/play.html](docs/play.html) from a copy of the repository. The page holds the chip itself, its Verilog compiled for the browser. Draw three letters, spoil the wire between the chip and itself, and watch what it hears and how close it was.

## A receiver in nine lines

This is the UART receiver. The alphabet has two letters: 0 is a low wire, 1 is a high wire.

```
again:  hunt 1 1        ; a start bit with at most one wrong tick
        read 8          ; eight data bits
        read 1 raw      ; the stop bit, as a letter
        geth r0 pop
        geth r1 pop
        bnl 1 again     ; not a stop bit: framing error or break
        shr r0 8
        out r0          ; to the host
        jmp again
```

The 10BASE-T receiver uses the same three commands with another alphabet:

```
        hunt 3 1        ; lock on either bit
        sync 1 1        ; two ones in a row end the delimiter
        read 32 crc     ; data, with the check sum on the way
```

No line of it knows that the code is Manchester. That is in the two drawings.

## What is inside

| Block | What it does |
|---|---|
| 4 threads | One instruction every 4 clocks each, 16 bit registers. Order, bytes and answers. Never an edge that needs exact timing |
| 4 voices | Say and hear letters on up to two wires each, any pin. Own tick rate, or ticks from a pin for SPI and I2C targets |
| Matcher | 32 ticks against 8 letters on every clock. The nearest letter, and how far it is |
| Tracking | The same comparison one tick early and one tick late moves the phase. It works for any alphabet |
| Speller | 16 states, used in both directions. NRZI and bit stuffing are only its contents |
| CRC | One per voice, up to 32 bits, any polynomial |
| Memories | 512 words of program and 1024 words of data, IHP SRAM |
| Host port | SPI up to 10 MHz. One thread can be reloaded while the other three run |

![The layout of the chip: four voices with their matchers on the left and in the middle, the threads and the host port on the right, two memories at the right edge](docs/area.png)

This is the layout after its repair, see below. Cells and memories fill 75 % of the 8x4 slot. The other quarter is empty: it holds filler or nothing. The filled part includes 14 % that does no protocol work: it carries the clock, delays signals that arrive too early and drives long wires.

| Part | Share of the 8x4 slot |
|---|---|
| 4 voices, without their matchers | 30.1 % |
| 4 matchers | 10.6 % |
| 4 threads | 7.7 % |
| 2 memories | 10.2 % |
| Host port, pins and the rest | 2.4 % |
| Clock tree and buffers | 14.1 % |
| Empty, or filler | 24.9 % |

A gate counts for the block whose registers it feeds. [tools/area.py](tools/area.py) makes the picture and the table.

**The layout was repaired once, after the 18 protocols.** In the first one 13 outputs of the memories had more load than their library allows, the worst 115.82 fF where 64 is the limit. Now there are 30 buffers more, 22 at pins of the memories and 8 before registers. The logic is the same. No pin is over the limit any more, and the worst pin of a memory has 40.93 fF. We built this layout here, and then [GitHub built the same one](https://github.com/RobMBSos/letterpress/actions/runs/53204861603): the same netlist, the same wiring and the same shapes, only the dates in the files differ. So anybody can build it again. The workflow `gds` does it with every push. [What was checked, and which warnings stay](docs/VERIFICATION.md#slow-edges-and-heavy-loads-in-the-layout).

The programmer's manual is [docs/ISA.md](docs/ISA.md).

## Programs

| Protocol | What the program does | Words of program | Verdict |
|---|---|---|---|
| UART, 300 baud to 3 Mbaud | Both directions at once, all 75 formats, errors, breaks, flow control | 58 + 79, with flow control 108 + 90 | holds. With flow control above 1.3 Mbaud in part: silence between characters |
| SPI, modes 0 to 3 | Controller up to 15 MHz with three selects. Target up to 4 MHz. A small flash memory at 500 kHz | 135, 39 to 77, 207 | holds |
| I2C | Controller up to 1 MHz, also with a second controller. Target with 256 registers up to 400 kHz | 120, 67 | holds |
| USB low speed | Device with control transfers and reports, or the host for one | 293, 319 | holds |
| 10BASE-T | Station with address filter, link pulses, collisions, half or full duplex | 495 | in part. It allows 10 ns of moved edges, the standard asks for 13.5. Two more limits |

"Holds" means every point of a sheet that was written from the standard before the program, judged by another AI model than the author of the program, in simulation. [docs/CORE.md](docs/CORE.md) has the limits, and what failed at first. The programs are in [tools/core](tools/core), each with a note for the host. They share a loader of 7 words.

UART, SPI controller and I2C controller fit in one load and run at the same time, up to 1 Mbaud without a loss. 10BASE-T needs all four threads.

[tools/programs.py](tools/programs.py) holds the first, small programs for the same five, 16 to 75 words each. They do one case of each protocol and are good to read. The pictures and the first tests use them.

## Learned after the first layout

The chip was laid out with the five protocols above in mind. Then we froze the Verilog and taught it six more, to see if the idea holds. Each one is a drawing of its letters and a program. The tests of all six pass on the gates of the layout too.

![The letters of the six protocols learned later](docs/learned.svg)

| Protocol | What it does | Words of program |
|---|---|---|
| CAN 2.0, 500 kb/s and 1 Mb/s | Sends and receives, acknowledges, gives way in arbitration, reports errors. Uses two threads | 257 |
| SWD, the debug port of Arm | Reads and writes registers, with parity, WAIT and the turnaround | 95 |
| JTAG | Reads the identities of a chain, loads instructions, exchanges registers | 73 |
| PS/2 | Host for a keyboard: commands, answers and keys | 54 |
| 1-Wire | Reads a DS18B20 thermometer and checks its sum | 51 |
| LED strip, WS2812 | Sends a picture | 25 |
| Recorder | Keeps 14,080 samples of any pin, one every two clocks. [tools/picture.py](tools/picture.py) reads the bit time and the jitter of the wire from them | 16 |
| Eight I2C memories | Eight memories of 128 bytes at eight addresses on one pair of wires, each with its own bytes and its own pointer, at 400 kHz without holding the clock | 110 |

They are in [tools/taught.py](tools/taught.py). Each is tested against a device written from its standard or data sheet.

### Twelve more

Then it learned twelve more, again with the same Verilog. Two AI models shared the work, and neither judged its own programs: the judge of a protocol, which makes and reads its signals, was written from the standard by the other model, before the program existed.

| Protocol | What it does | Words of program | Judge by | sigrok reads it | On the gates |
|---|---|---|---|---|---|
| S/PDIF, 48 kHz stereo | Sender, receiver | 83, 118 | Astra | yes | short |
| HDMI-CEC | Sends, hears and acknowledges in one program | 177 | Astra | yes | short |
| MDIO, clause 22, 2.5 MHz | Controller | 41 | Astra | yes | short |
| LIN 2.x, 19200 baud | Commander, responder | 149, 139 | Astra | yes | short |
| NEC infrared | Sender with its carrier, receiver | 65, 68 | Astra | yes | short |
| DShot600 | Sender | 22 | Astra | no decoder | short |
| MIL-STD-1553B | Bus controller, remote terminal | 111, 100 | Opus | no decoder | full |
| ARINC 429, 100 and 12.5 kb/s | Sender, receiver | 22, 35 | Opus | no decoder | full, 12.5 kb/s short |
| DMX512 | Sender, receiver | 34, 49 | Opus | yes | full |
| DALI | Controller | 63 | Opus | yes | short |
| Modbus RTU, 19200 and 115200 baud | Responder, reads registers | 152, 130 | Opus | yes | 115200 full, 19200 short |
| USB Power Delivery | Sends and answers messages with their acknowledge | 217, 231 | Opus | yes | full |

Each role uses one thread and one voice. The words include the 10 that load the alphabet. Astra is GPT-6.3 Astra and Opus is Claude Opus 5.6. The programs are in [tools/more](tools/more), and each one begins with what it leaves to the host and what it leaves out. Most speak a part of their standard, not all of it: [the limits](docs/VERIFICATION.md#twelve-more-protocols). "Full" is one run of the same test as on the RTL, "short" is a smaller one. **All of this is simulation.** None of the 23 protocols has run on a real board or with a real device.

### Ten that we did not choose

We picked all of the above. So we published a pool of 36 protocols that people use, and a public random number that did not exist at that time drew ten of them. Every result is published, in the order of the draw:

| Result | Protocols |
|---|---|
| Works | EM4100 tag, DCF77 radio clock, step and direction of a motor, AUD branch trace, Gray code encoder |
| Works in part | SDA 2506 EEPROM, LPC, AVR PDI, TDM audio, FlexRay |
| Does not fit | None. LPC did not fit at first |

That is after one round of corrections. At the first run of the judges it was four, five and one. LPC runs at 1.5 MHz instead of 33, and FlexRay is frames and symbols, not a whole node. They are not in the counts above. [docs/DRAWN.md](docs/DRAWN.md#the-result) has the rules, what failed and what is missing.

## What is different from PIO and PRU

The announcement names the PIO of the RP2040 and the PRU cores of TI's Sitara parts. Both can learn new protocols. The difference is what you write. A PIO or PRU program says when to look at the wire and what each look means. Here the shape of the signal is data, and the chip finds the nearest drawing and counts the wrong ticks.

| | [RP2040 PIO](https://datasheets.raspberrypi.com/rp2040/rp2040-datasheet.pdf) | [PRU of the AM335x](https://www.ti.com/lit/pdf/spruh73) | Letterpress |
|---|---|---|---|
| Engines | 2 blocks of 4 state machines | 2 cores of 32 bits | 4 threads, each with a voice |
| Clock | 133 MHz, or 200 MHz at 1.15 V | 200 MHz | 60 MHz |
| Program memory | 32 instructions for each block | 8 KB for each core | 512 words for all |
| A line code is | A program | A program | Up to 8 drawings and a table of 16 states |
| Follows the sender's clock | In the program | In the program | In hardware, by comparing one tick early and late |
| Check sums in hardware | CRC-32 and CRC-16-CCITT, in the DMA | CRC-32, in the Ethernet block | Any polynomial up to 32 bits, one for each voice |

The official PIO receiver for [Manchester code](https://github.com/raspberrypi/pico-examples/blob/master/pio/manchester_encoding/manchester_encoding.pio) has six instructions. It waits for the edge in the middle of each bit, and one sample decides what comes next. [Differential Manchester](https://github.com/raspberrypi/pico-examples/blob/master/pio/differential_manchester/differential_manchester.pio) is another program, of ten. In our [sealed round](docs/SEALED.md) one listener heard 256 drawn protocols, 34 of them with the two letters of Manchester. Only the alphabet and the lengths of the frame and its check sum changed. That listener is longer: 36 to 48 words, 7 to load the alphabet and 59 of alphabet. It also finds the start and end of a frame and checks its sum. The PIO examples do not.

PIO and PRU are better at other things. Their clocks are faster, and each of our threads runs one instruction in four clocks. PIO can move 30 pins at once, fed by DMA. A voice has two wires. A PRU is a general processor that reaches the whole chip around it. Both have been silicon for years. Letterpress is a simulation and a layout. Its letters have at most 16 ticks, and need edges if the sender has its own clock.

## How it was checked

The short version is below. [docs/VERIFICATION.md](docs/VERIFICATION.md) has the method, the errors that each step found, and what is not covered.

- **A second chip, written from the manual only.** The golden model in `model/` was written without seeing the RTL. Random programs, random alphabets and shaken wires run on both, and every result is compared.
- **Devices written from the standards only.** `test/standards.py` knows nine of the protocols and imports nothing of ours. It found an error that the chip and the model shared.
- **Proofs.** No program in one thread can change what another thread does, or when. The matcher always reports the nearest letter. An abort lets go of the wires on the next clock. These hold for every program and every alphabet, not only for the ones we tried.
- **Decoders that are not ours.** The sigrok decoders that engineers use on real logic analysers read the wires of the chip in 19 protocols, and print what the tests asked for in 110 of 110 readings. They found a late CAN acknowledge that our own nodes had accepted.
- **A sealed round.** A public random number that did not exist when the files were published draws 256 line codes that nobody chose. The chip says and hears each one with the same two programs. It passed 256 of 256. [docs/SEALED.md](docs/SEALED.md) has the rules, and `tools/sealed.sh "any words"` draws your own.
- **The five main protocols, crossed.** One AI model wrote the sheet and the bench, the other one the program. The first verdicts stay published, also the bad ones. [docs/CORE.md](docs/CORE.md) has them all.
- **A public draw.** The same idea with protocols that people use. Of ten that a public random number drew, five work and five work in part. The judge of each one was written first, by another AI model than the program. [docs/DRAWN.md](docs/DRAWN.md) has the pool, the rules and the result.
- **The same pins, twice.** `tools/five.sh` needs only Node and Python and takes less than a minute. A seed draws an alphabet, the chip says and hears bytes on clean and on damaged wires and sends a 10BASE-T frame, and the model gets the same pins. With 40 seeds they agree on 71 million clocks, 199,478 letters and every word. The 33 bytes that damage turned into other valid bytes are printed, wire by wire.
- **Better ears, same Verilog.** After the first layout we improved only the words loaded into the chip. On bad wires, with line codes that nobody chose, it now loses 63 of 9,000 good frames, before 1,056. One wrong frame was reported as good, before none. [The test and its limits](docs/VERIFICATION.md#drawn-codes-on-bad-wires).
- **Damaged signals.** Bursts, spikes, silences and cuts on 10BASE-T, USB and CAN. In these tests nothing wrong was reported as good, and the next clean frame comes in.
- **Everything goes through the pins**, so the same tests run on the gates of the layout.

## Run it

Node and Python are enough for the first line. For the others, Docker is the only thing to install.

```sh
tools/five.sh 4                 # chip and model on the same pins, less than a minute, no Docker
tools/test.sh                  # every test, in Verilator
tools/test.sh four_protocols   # one test
tools/judge.sh                 # every test, then the sigrok decoders read the wires
tools/more_a.sh                # six of the twelve later protocols
SEEDS=5 tools/more_b.sh        # the other six
tools/more_mistakes.sh         # the same tests with wrong programs, each one has to be noticed
test/core_round/bench.sh uart  # a complete program. docs/CORE.md has the others
tools/drawn_astra.sh           # five of the ten drawn protocols
tools/drawn_opus.sh lpc        # one of the other five
tools/sealed.sh "any words" 50  # protocols drawn from your seed, said and heard
python3 tools/relay.py score --run mine  # percent of good frames lost on bad wires
python3 -m unittest discover -s model
fv/run.sh                      # the proofs
web/build.sh                   # docs/play.html from the Verilog
tools/harden.sh mine           # the layout, with the official tool version
tools/precheck.sh mine         # the official precheck
```

## How AI was used

The architecture, the RTL, the model, the tests and this text were written with AI models (Claude and Codex) under the direction of the author. Two models proposed an architecture each without seeing the other's. The golden model and the RTL were written by different models, and the only thing they shared was the manual. Where they disagreed, the manual was made clearer first, and then the side that was wrong was fixed.

Later GPT-6.3 Astra (through Codex), Claude Opus 5.6 and Gemini 4 Neon each wrote an improvement of `tools/teach.py`, ranked on seeds they had not seen. Gemini's was the best and is the one published here.

The twelve protocols in `tools/more` were crossed. GPT-6.3 Astra wrote the judges for S/PDIF, HDMI-CEC, MDIO, LIN, NEC and DShot600 from the standards, and Claude Opus 5.6 wrote the programs. For MIL-STD-1553, ARINC 429, DMX512, DALI, Modbus and USB Power Delivery it was the other way round. The judges came first and the author of a program could not change them. Each model also wrote the test bench around its own programs. One judge was changed after that, the one for HDMI-CEC: the author of the program reported a doubt, and the author of the judge decided it.

The complete programs for the five main protocols were crossed too. Claude Opus 5.6 wrote I2C and USB, and GPT-6.3 Astra UART, SPI and 10BASE-T. The other model wrote the sheet, the model of the far end and the bench.

The ten drawn protocols were crossed in the same way, five programs each. There the author of the judge also wrote the test bench, and the author of a program saw only a sheet of what it has to do.

## Licence

Apache 2.0. The step that powers the memories (`odb_stripes.py`, `librelane_plugin_sram_pdn.py`) comes from [Ken Pettit's PRISM entry](https://github.com/kdp1965/ihp-um-janestreet-prism). The memory models in `test/sram_model` are from IHP.
