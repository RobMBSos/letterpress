# The public draw

The [sealed round](SEALED.md) drew line codes that nobody uses. This one draws protocols that people do use, and again we do not choose them.

The chip learned six protocols after its first layout. We picked those six, so a reader may fairly ask which ones we tried and did not show. Here somebody else made the list, a public random number that does not exist yet picks from it, and every result is published, also the bad ones.

## The pool

The list is every protocol decoder of the [sigrok](https://sigrok.org) project, as `sigrok-cli -L` prints it in the image that `tools/judge.sh` uses: 111 decoders of libsigrokdecode 0.5.3. Engineers wrote them for the wires that they had to read.

A decoder is out only for one of these reasons. `test/pool.py` has the reason for each one.

| Out because | Decoders |
|---|---|
| It decodes what is inside the protocol of another decoder: a device on a bus, or a layer above | 47 |
| The chip speaks it already: UART, SPI, I2C, USB low speed, CAN, JTAG, SWD, 1-Wire, PS/2, WS2812 | 10 |
| We begin work on it now, so it would not be fair: S/PDIF, HDMI-CEC, MDIO, LIN, NEC infrared, USB Power Delivery, DALI, DMX512, Modbus RTU | 9 |
| It is analysis or a helper, not a protocol: `counter`, `guess_bitrate`, `i2cdemux`, `i2cfilter`, `jitter`, `ook_vis`, `signature`, `timing` | 8 |
| It is a copy of other entries: `ieee488` reads the same two buses as `gpib` and `iec` | 1 |

**"The chip cannot do it" is not a reason.** The other 36 are the pool:

> `ac97` `am230x` `aud` `avr_pdi` `dcf77` `dsi` `em4100` `em4305` `flexray` `gpib` `graycode` `i2s` `iec` `ir_rc5` `ir_rc6` `lpc` `maple_bus` `mcs48` `microwire` `miller` `morse` `ook` `parallel` `pwm` `qi` `rc_encode` `sda2506` `sdcard_sd` `seven_segment` `stepper_motor` `swim` `t55xx` `tdm_audio` `tlc5620` `wiegand` `z80`

Four choices could have gone the other way:

- `st7735`, a display, is out as a device on SPI. Its decoder reads the wires itself, because the display has one wire more than SPI.
- `parallel` is in, although sigrok calls it a utility. It is a bus.
- `graycode`, `pwm`, `seven_segment` and `stepper_motor` are in, although they are closer to signals than to protocols. They are easy. If they are drawn, read them that way.
- `microwire` is in, although it is close to SPI.

## What we expect

Written before the draw, from the pins and clocks in [ISA.md](ISA.md). It decides nothing: all of these stay in the pool, and if one is drawn it is tried and published. The chip has 14 outputs and 13 inputs, 8 of them on shared pins, and a letter lasts at least two clocks of 60 MHz.

| Decoder | We expect | Why |
|---|---|---|
| `z80` | Does not fit | 8 data wires, 16 of address and 5 of control. The address alone is more than the outputs or the inputs of the chip. Cycles without an address may fit |
| `lpc` | Does not fit | The clock of the bus is 33 MHz, so a bit lasts 1.8 clocks of the chip. Pins are not the limit. With a slower clock a part may fit |
| `gpib` | A part at best | A controller that talks and listens drives 8 data wires and 7 others. That is one more than the chip has. One role in one direction may fit |
| `flexray` | A part at best | 10 Mb/s is six clocks for a bit, so frames are open. A whole node also keeps the common time of the network on two channels |
| `ac97` | A part at best | The codec makes the clock, 12.288 MHz, and takes the data of the controller half a period after they may change. That is 2.4 clocks of the chip, and an input alone passes two flip-flops. The side of the codec has no such limit |

For the other 31 we see no limit of pins or speed. That is a guess from the manual. No program was written for any of them, and more of them may fail.

## The draw

The seed is round **6774086** of the drand beacon, the default chain of the League of Entropy. Its value comes out on **2026-12-30 at 18:00:00 UTC**. Nobody can know it before, and anybody can read it after at `https://api.drand.sh/public/6774086`.

This file and `test/pool.py` are pushed to GitHub before that moment. GitHub keeps the time of the push.

The seed is the text `drand 6774086 VALUE`, with one space between the three and the value as 64 small hexadecimal digits, as in the sealed round. For each name of the pool we take the SHA-256 of the seed, a new line and the name. The ten names with the smallest results are drawn, in that order.

```sh
python3 test/pool.py "drand 6774086 VALUE" 10
```

Any other tool gives the same ten:

```sh
seed="drand 6774086 VALUE"
for name in $(python3 test/pool.py | awk '$1 == "pool" {print $3}'); do
  echo "$(printf '%s\n%s' "$seed" "$name" | shasum -a 256 | cut -c1-64) $name"
done | sort | head -10
```

## The rules

1. **One draw.** Ten protocols, no second draw, and none is exchanged for another.
2. **All ten are published**, with their result, in the order of the draw.
3. **The chip does not change.** The RTL is that of commit `9ddc23c`. `git diff 9ddc23c -- src` shows nothing. (That was so in the whole round. On 1 January 2027 the layout was repaired, so the command shows `src/config.json` now. `git diff 9ddc23c -- 'src/*.v' 'src/*.sv'` still shows nothing.) A protocol gets an alphabet, a program and data, and one chip with its four threads. Its clock is 60 MHz. Only if one message lasts longer than a tenth of a second, as one of `dcf77` does with its minute, may the clock be slower, because the simulator needs 9 to 26 hours for a minute at 60 MHz. The report says so then.
4. **Work begins after the draw.** Until then nobody writes a program for a protocol of the pool.
5. **The judges are not the authors.** The sigrok decoder reads the pins of the chip, as in judge 7 of [VERIFICATION.md](VERIFICATION.md). Where a device takes part, a model of it is written from its standard or data sheet by somebody who does not see the program. The author of the program does not see the code of the model.
6. **The speed is one that the standard allows.** If the chip needs a slower one, the result is at best "works in part".
7. **What is outside is named.** Pull-ups, line drivers, transformers, radio and light are not on the chip. The report says what a real wire would need.
8. **The contents are random**, from a seed that the report gives.
9. **The pool and the rules stay as they are.** If something in them turns out to be wrong, it is written down here, and the text above does not change.

## What counts

| Result | When |
|---|---|
| **Works** | The decoder reads the right contents from what the chip says, all of them and no more. Where a device takes part, the model of the device agrees too: it accepts what the chip says, and the chip reports what the device said |
| **Works in part** | The same holds, but for less than the protocol: a role, a kind of message or the speed is missing. The missing part is named |
| **Does not fit** | Anything else, with the reason: pins, speed, memory or something that we could not do. A protocol that we did not finish in time is here too, and says so |

If a decoder has a fault that stops it from reading a signal made from the standard, that signal is published and the protocol counts at best as "works in part".

## The result

**Of the ten, five work, five work in part, and none is left out.** That is after one round of corrections. When the judges ran for the first time, four worked, five worked in part and one did not fit.

The seed is `drand 6774086 36860afc1604418e78cf671d0481deccf5f0aa6e55fcdc62e0c87703da048162`. These are the ten, in the order of the draw:

| | Protocol | First | Now | What works | What is missing |
|---|---|---|---|---|---|
| 1 | `em4100`, RFID tag | Works | **Works** | The tag. Random numbers, repeated without a gap, at 32 and 64 cycles of the field for a bit, in fields of 100, 125 and 150 kHz | Nothing that we asked for. Tags with biphase or PSK, which the decoder does not read, are outside |
| 2 | `dcf77`, radio clock | In part | **Works** | The station and the clock. Every field, changes of the hour, day, month, year and time zone, the leap second. Damaged minutes are refused | Nothing that we asked for. The chip clock is 1600 Hz here, see below |
| 3 | `sda2506`, EEPROM | In part | In part | The controller. Read, erase and write, with both sequences of the data sheet | The decoder reads a right signal wrongly at some sample rates |
| 4 | `lpc`, bus of PC boards | **Does not fit** | In part | Host and peripheral. I/O, memory and firmware cycles, waits, errors, a cycle that is given up | The speed: 1.5 MHz as host and 1.2 MHz as peripheral instead of 33. More below |
| 5 | `stepper_motor` | Works | **Works** | STEP and DIR for a real driver chip, up to 250,000 steps a second, with turns and pauses | Nothing that we asked for |
| 6 | `avr_pdi`, debug port of AVR XMEGA | In part | In part | Programmer and target. All eight instructions, guard times, BREAK, faults on the line | The decoder stops at a BREAK |
| 7 | `aud`, branch trace of Renesas | Works | **Works** | The processor side at 10 and 15 MHz, all four widths, interrupted addresses | Nothing that we asked for. 20 MHz is allowed too and does not work |
| 8 | `tdm_audio` | In part | In part | Sender and receiver, each as master and as slave, 8 slots of 32 bits, 16 of 16 and others | The decoder cannot read one of the two formats. As a slave that sends, the chip is too slow for 8 slots at 48 kHz |
| 9 | `flexray` | In part | In part | Frames up to 254 bytes and symbols, both channels, both directions, at 2.5, 5 and 10 Mbit/s. One time slot that follows another node | A whole node: startup, wakeup, common time, schedule |
| 10 | `graycode`, rotary encoder | Works | **Works** | Encoder and counter with 2 to 8 wires, up to 400,000 steps a second. A jump is reported | Nothing that we asked for |

"What we asked for" is a sheet for each protocol, `test/drawn_round/<name>_scope.md`. It says what "works" means, and was written from the standard or data sheet before the program existed. "Works" is about that sheet. It does not mean that every option of the standard is there. `graycode` and `stepper_motor` are closer to signals than to protocols, as said above. They were easy.

### The corrections

**The rules do not say whether a program may be corrected after its judge has seen it.** We should have written that down before the draw. The coordinator allowed one round, after the first results were known. If you do not accept that, take the column "First".

The first run found five faults, in four of the ten programs:

| Protocol | Fault | How it was found |
|---|---|---|
| `dcf77` | A clock that starts in second 58, just after the mark, lost the first whole minute | 38 of 39 checks held |
| `tdm_audio` | A receiver that takes the frame signal with the bit clock missed the first frame of the chip as master | 182 of 219 |
| `avr_pdi` | The programmer left no 1 between a BREAK and the next byte. The target never answered and the chip waited for ever | 62 of 68 |
| `lpc` | Inputs were taken too late. The other side may change them 2 ns after the clock, and the chip needed up to about 17 | 85 to 91 of 228, with this and the next |
| `lpc` | The peripheral answered one clock early | |

As host, `lpc` also worked only if the clock of the bus stood still at the start. The bench told this but did not count it: none of 12 checks with a running clock held. The programs of the other six did not change what they do after the first run.

After the corrections the bench got more checks, and none was made easier. Some checks are only told: they are printed, but they do not decide. These are the counts now:

| Protocol | Checks that decide | Hold | Only told | Of these, fail |
|---|---|---|---|---|
| `dcf77` | 42 | 42 | 0 | 0 |
| `tdm_audio` | 219 | 218 | 0 | 0 |
| `avr_pdi` | 78 | 78 | 7 | 0 |
| `lpc` | 452 | 452 | 276 | **50** |
| `graycode` | 77 | 77 | 0 | 0 |

The one of `tdm_audio` is the 192,292 frames a second at 192 kHz, see the next list. The 50 of `lpc` are **all 48 checks of the times of its outputs**, and 2 of 12 with a clock or a sender outside of what we asked for. The other 216 use a friendlier other side, which moves its signals at the falling edge, and they hold.

In the bench of the other five every check that decides holds: 6 for `em4100`, 3 for `sda2506`, 2 for `stepper_motor`, 2 for `aud` and 34 for `flexray` with one seed. These checks are larger, one is often a whole program run. It also prints a `NO` that does not decide in three cases, and all three are in the lists below: the decoder of `sda2506`, the wrong end of a frame at 10 Mbit/s, and the whole node of `flexray`.

### What the coordinator decided before the programs

Where the rules left a choice, the stricter reading was taken.

- `sda2506`, `avr_pdi`, `tdm_audio` and `lpc` can be "works in part" at best, because the decoder cannot read one right signal of each.
- `lpc` with a slower clock still has to keep the set-up and hold times of the receiver, and two sides may never drive the bus at once. If an output is late, that is named and does not decide.
- `dcf77` may still count as "works": at a leap second the decoder prints a warning and reads every field right.

### What the chip does not do

- **`lpc`, speed:** At 33 MHz four bits last 1.8 clocks of the chip, and a letter needs two.
- **`lpc`, late outputs:** An output has to change 2 to 11 ns after the clock rises, and to let go of the bus within 28. None of the 48 checks of this holds. In a regular cycle the four data wires change after 50 to 83 ns and let go after 50 to 67, and `LFRAME#` of the host changes after 101 to 167. It takes longer when a cycle is given up. The host then moves `LFRAME#` after up to 427 ns. The peripheral lets go after up to 799 ns at 1.2 MHz, and up to 1551 at slower clocks, because it looks at `LFRAME#` only while the clock is low and then needs about 360 ns more. That is still before the clock rises again. The bus works only because the clock is slow.
- **`lpc`, a late sender:** The peripheral fails if the other side is ready only 7 ns before the clock rises, which is all the set-up time that a receiver may ask for. Those are the 2 of 12. Table 18 of the data sheet SST49LF080A does not allow such a sender at a slow clock: outputs are valid 2 to 11 ns after the rise, whatever the period is. We did not have the PCI specification, from which LPC takes its times.
- **`lpc`, functions:** There is no DMA and no bus master. A firmware peripheral cannot wait on a write or report an error. The chip needs a reset after each cycle.
- **`tdm_audio`:** As a slave it sends up to a bit clock of 5.4 MHz, and 8 slots of 32 bits at 48 kHz need 12.288. It receives up to 12.5 MHz as slave and 10 as master, and sends up to 15 as master. One source goes to 24.576. At 192 kHz as master it makes 192,292 frames a second, which is over the limit. That is the check that does not hold.
- **`flexray`:** This is not a node. It cannot start or wake a network, correct its clock by several others, or keep a schedule. It has one slot for each channel. **At 10 Mbit/s it takes a frame with a wrong end as a good one**, if both check sums are right.
- **`avr_pdi`:** The programmer runs up to 2 MHz and the target from 10 to 375 kHz. The sources name no highest speed. The target is a memory of 256 bytes, not a real microcontroller.
- **`aud`:** Only 10 and 15 MHz. The standard allows 10 to 20.

**The clock of the chip** is 60 MHz, but 1600 Hz for `dcf77`, as rule 3 allows, because one message lasts a minute.

### What the decoder cannot read

These signals follow the standard. They are kept in the self-checks of the models, or made by the bench.

- **`sda2506`:** The decoder waits the wrong time before it takes a bit of an answer. At 800 kHz it reads every byte. At 60 MHz it gets the bit before.
- **`lpc`:** It reads only reads without waits, and only if the data change after the falling edge. It does not read writes, waits, firmware cycles, or data that change after the rising edge, as the standard has it.
- **`avr_pdi`:** It stops with an error at the end of a BREAK.
- **`tdm_audio`:** It has no option for the left-justified format and reads it one bit late.

In all these cases our model judged alone. It also judges the last step of `graycode` and `stepper_motor`, which the decoders never print.

### What was not tried

- **No real wire and no real device.** All of this is simulation, without noise. The far ends are programs.
- `avr_pdi`: the protection and the times of a real flash memory. `stepper_motor`: the longest pauses, up to 9.5 minutes. `aud`, `em4100`: clocks other than those in the table.
- **Gates.** The checks above ran on the Verilog. A much shorter test ran on the gates of the layout, for example only the start of one number for `em4100`. It passed for all ten. When this page was first published, on 31 December 2026, it had passed for nine: the one for `graycode` had been stopped before its end. It was run again after that, and all its 22 tests passed, with 2 to 8 wires for the encoder, the counter and the jumps. The jumps ran in a run of their own. On 1 January 2027 all ten passed once more, on the [repaired layout](VERIFICATION.md#slow-edges-and-heavy-loads-in-the-layout).

### What a real wire needs

| Protocol | Outside the chip |
|---|---|
| `em4100` | Coil, rectifier, a clock taken from the field, a switch that loads the coil |
| `dcf77` | A receiver module for 77.5 kHz. A station needs a transmitter |
| `sda2506` | A pull-up on the data wire, and levels of 5 V |
| `lpc` | Pull-ups, drivers for PCI levels, the clock of the board, and a board that runs this slowly |
| `stepper_motor` | A driver chip such as the DRV8825, its supply and the motor |
| `avr_pdi` | Level shifting and a pull-up on the data wire |
| `aud` | Level shifting and the probe |
| `tdm_audio` | The converters and their system clock |
| `flexray` | A bus driver for each channel, termination and cable |
| `graycode` | Disc, light, sensors and pull-ups. Mechanical contacts also need a filter |

### What we had expected

`lpc` was expected not to fit, with a part at a slower clock. That is what came out, after the corrections. `flexray` was expected to be a part at best, and it is.

For the other eight we saw no limit of pins or speed. **That was wrong for two:** `tdm_audio` is too slow for the usual 8 slots at 48 kHz when it sends as a slave, and `aud` does not reach its 20 MHz. We also did not foresee that four of the ten decoders cannot read a right signal.

### Who did what, and how to repeat it

Two AI models from different companies crossed the work. Claude Opus 5.6 wrote the programs for `em4100`, `sda2506`, `stepper_motor`, `aud` and `flexray`, and GPT-6.3 Astra wrote their models and judged them. For the other five it was the other way round. The models came first and did not change afterwards. The coordinator repeated both benches with seeds that the authors did not know. The author of this text wrote none of the programs, models or benches, and ran both benches again with a new seed.

The programs are in [tools/drawn](../tools/drawn), each with a note for its host. The sheets, models and benches are in [test/drawn_round](../test/drawn_round).

```sh
SEED="any words" TAPES=yes tools/drawn_astra.sh             # the programs of Opus, with the sigrok decoders
for name in graycode tdm_audio avr_pdi lpc dcf77_sender dcf77_clock dcf77_damage; do
  SEED="any words" TAPES=yes tools/drawn_opus.sh $name      # the programs of Astra
done
WRONG=yes tools/drawn_astra.sh em4100                       # a program with a mistake, which has to be noticed
```

All contents come from the seed (rule 8). The seeds of the authors were `draw-1` to `draw-5` for the first line, which is `SEED=draw SEEDS=5`, and `letterpress`, `b` and `second` for the others. Ours was `publish 2026-12-31`. The decoders need the image `letterpress-sigrok`, which `tools/judge.sh` builds.
