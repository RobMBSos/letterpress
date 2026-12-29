# The public draw

The [sealed round](SEALED.md) drew line codes that nobody uses. This one draws protocols that people do use, and again we do not choose them.

The chip learned six protocols after its layout was finished. We picked those six, so a reader may fairly ask which ones we tried and did not show. Here somebody else made the list, a public random number that does not exist yet picks from it, and every result is published, also the bad ones.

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
3. **The chip does not change.** The RTL is that of commit `9ddc23c`. `git diff 9ddc23c -- src` shows nothing. A protocol gets an alphabet, a program and data, and one chip with its four threads. Its clock is 60 MHz. Only if one message lasts longer than a tenth of a second, as one of `dcf77` does with its minute, may the clock be slower, because the simulator needs 9 to 26 hours for a minute at 60 MHz. The report says so then.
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

Not drawn yet.
