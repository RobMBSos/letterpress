# AUD: host interface

Program: `tools/drawn/aud.py`. It is the trace source, the side of the processor. All four threads, three voices and six pins. 303 words of program with the loader. Nothing else runs beside it.

## Load

```python
for thread, source, names, data in aud.parts(clock=0, sync=1, data=(2, 3, 4, 5), mhz=10):
    for address, words in data.items():
        await chip.write(DATA, address, words)
    await chip.load(thread, source, names)
await chip.run(15)                  # all four together
```

| Argument of `parts` | Meaning |
|---|---|
| `clock`, `sync` | Pins of AUDCK and /AUDSYNC, 0 to 13 |
| `data` | Pins of AUDATA0, 1, 2 and 3, in this order |
| `mhz` | Clock of AUDCK: 10 or 15 |
| `wrong` | `True` gives a program with one mistake. It has to break "the unchanged upper bits of the last completed address": the program takes an interrupted address as the base of the next one. A list without `cut` does not show it |

The program uses the data memory from 0 to 575. The host has 576 to 1023.

## Pins

All six are outputs, driven both ways, and released before `run` and after a stop. From about 30 us after `run` AUDCK runs without a break, /AUDSYNC is high and AUDATA is 3 (idle). `run` stands for the reset of the processor: the first address is compared with zero.

| | 10 MHz | 15 MHz |
|---|---|---|
| Clocks of the chip in one period, high | 6, 3 | 4, 2 |
| /AUDSYNC moves after the rise | 16.7 ns | 33.3 ns |
| AUDATA0 and 1 | 16.7 ns | 16.7 ns |
| AUDATA2 and 3 | 33.3 ns | 33.3 ns |

These are the edges at the chip, without the difference between two output pads. The wires keep their levels until one of these times after the next rise.

## A list of branches

`aud.branch(address, pause=0, cut=0)` makes the three words of one destination.

| Word | Content |
|---|---|
| 0, 1 | Destination, low and high half |
| 2 | [14:8] `pause`: idle clocks after the last nibble, 0 to 127. [3:0] `cut`: 0, or 1 to 7: the next branch interrupts this one after so many nibbles. Bit 15 has to be 0 |

The chip chooses the width: the shortest of 1, 2, 4 and 8 nibbles that covers every bit that differs from the last completed address. If `cut` is not smaller than that width, the address goes out whole. A cut address has no pause and does not become the base. The last branch of a list is never cut.

Write 1 to 63 branches from any address of the free memory and send `aud.start(address, count)` to the mailbox of thread 3: count in [15:10], address in [9:0].

The chip first builds the whole list, for about 2 us for each clock of AUDCK that it lasts, and the trace stays idle until then. Then the list goes out in one piece: with a pause of 0 the next command follows directly after the last nibble. At the end the trace is idle for at least one clock.

## Answers

Thread 3 sends one word for each list. The next list waits until it is read.

- 0: the list is out, or its last 32 clocks are just leaving. Wait 5 us before you look at the last address.
- 1: the list is longer than 1024 clocks of AUDCK, with one command and its nibbles for each branch and all pauses. Nothing went out, and the base is the one from before.

A list with a count of 0 is ignored without an answer.

## Limits

- Between two lists there is a rest of a few microseconds up to two milliseconds, while the chip builds.
- A clock of 20 MHz is only three clocks of the chip, so AUDCK would be high for a third or two thirds of the time. 12 MHz is five, with 40 or 60 percent exactly on the limit. Both are left out.
- A cleared run bit releases all wires at once, also in the middle of an address. Clear all four bits together, and start all four together.
