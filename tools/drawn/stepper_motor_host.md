# STEP and DIR: host interface

Program: `tools/drawn/stepper_motor.py`. One thread, one voice and two pins drive one motor. 87 words of program with the loader, 80 more for each further motor. Up to four motors run side by side, each with its own list, and nothing couples them.

## Load

```python
for thread, source, names, data in stepper_motor.parts(step=0, direction=1, thread=0):
    for address, words in data.items():
        await chip.write(DATA, address, words)
    await chip.load(thread, source, names)
await chip.run(1 << thread)         # one bit for each thread that is used
```

| Argument of `parts` | Meaning |
|---|---|
| `step`, `direction` | Pins, 0 to 13. Default 0 and 1 |
| `thread` | 0 to 3 |
| `base` | Where its 64 words of data memory are. Default 64 x thread |
| `wrong` | `True` gives a program with one mistake. It has to break "DIR must be stable from 650 ns before STEP rises" |
| `clock` | Clock of the chip in Hz, 60e6 |

Load it before `run`. The bytes of a list may be written while the program runs. Lists may use every word of the data memory that is not in the 64 words of a thread.

## Pins

| Pin | Direction | Before `run` and after a stop | At rest |
|---|---|---|---|
| STEP | output, driven both ways | released | low |
| DIR | output, driven both ways | released | low, later the level of the last step |

Use P0 to P7 on a real driver. The DRV8825 has pull-downs, so a released wire is low there. P8 to P13 are high while they are released. They fall after `run`, which is no step, but the change to high when the chip gets power can be one. Allow 20 us after `run` until the wires rest.

## A list of moves

A list has 1 to 63 moves of four words each. `stepper_motor.move(steps, interval, change=0)` makes the four words.

| Word | Content |
|---|---|
| 0 | [15] 1 = up (DIR high), 0 = down. [14:0] number of steps. 0 is a pause of one interval |
| 1 | Interval, 15 to 32767 units |
| 2 | Slow part: this many times 32768 units are added to every interval. Normally 0 |
| 3 | Change, signed. It is added to word 1 after every step. A sum below 15 or above 32767 is not taken, the interval stays |

A unit is 16 clocks, 0.26667 us at 60 MHz. Speed = 3 750 000 / interval steps a second. The shortest interval, 15, is 250 000 steps a second, which is the limit of the DRV8825. With a clock that can be faster than 60 MHz use 16.

Write the list, then send `stepper_motor.start(address, moves)` to the mailbox of the thread: moves in [15:10], address of the first word in [9:0].

Every step comes one interval **after** the step before it. A move begins with its own interval, then its first step. There is no gap between two moves of one list, so all times inside a list are exact to one clock. The first step of a list comes one interval after the chip took the word, at most 2 us later. The host cannot stop a list, except with the run bit.

## Answers

Two words for each list, in this order. The next list waits until both are read.

1. Status. 0: all moves done. 1: a move with an interval below 15 or above 32767 was found. The moves before it are done, it and the ones after it are not.
2. Position: 16 bits, signed, up is positive. It is 0 after `run`.

The position is also in the data memory at `base + 59` and can be read at any time. It counts a step when its letter begins, just before STEP rises.

## Limits

- STEP is high for 2.0 us. It is low for the rest of the interval, 2.0 us or more. DIR moves 0.8 us before STEP rises, at the earliest 3.2 us after the rise before it.
- Longest interval: 32767 + 65535 x 32768 units, 9.5 minutes.
- A cleared run bit releases both wires at once, also in the middle of a pulse. The position then starts at 0 again.
- The program does not listen to the driver. A step that the driver loses is not noticed.
