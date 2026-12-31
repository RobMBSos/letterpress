# EM4100: host interface

Program: `tools/drawn/em4100.py`. One thread, one voice and two pins are one tag. 46 words of program with the loader.

## Load

```python
for thread, source, names, data in em4100.parts(field=8, out=8, cycles=64):
    for address, words in data.items():
        await chip.write(DATA, address, words)
    await chip.load(thread, source, names)
await chip.run(1 << thread)
```

| Argument of `parts` | Meaning |
|---|---|
| `field` | Input pin for the clock of the field, 0 to 12. Default P8 |
| `out` | Output pin for the modulation, 0 to 13. Default P8. P8 to P12 have separate inputs and outputs, so both may have the same number |
| `cycles` | Cycles of the field in one bit: 64 (option A6) or 32 (option A5) |
| `thread`, `base` | Thread 0 to 3, and where its 59 words of data memory are. Default 64 x thread |
| `wrong` | `True` gives a program with one mistake. It has to break the even parity of the rows |

## Pins

| Pin | Direction | Level |
|---|---|---|
| `field` | input | The clock of the field, 100 to 150 kHz, one rising edge a cycle, high and low each at least 50 ns. The chip has no other clock for the tag: no field, no movement |
| `out` | output, driven both ways | High = the switch is off. Released until the first identifier is there: P8 to P13 then read high, P0 to P7 need a pull-up |

Manchester as in fig. 6 of the data sheet: a one falls in the middle of the bit, a zero rises. For the sigrok decoder that is `polarity=active-high`.

## Host

1. Write the three words of `em4100.identifier(customer, data)` anywhere outside the 59 words of the thread. Word 0: the customer (8 bits) in [15:8], [7:0] zero. Word 1: data [31:16]. Word 2: data [15:0].
2. Send the address of word 0 to the mailbox of the thread.

The stream begins at once, with the next cycles of the field: one stop bit (a zero), then whole frames of 64 bits for ever. The stop bit in front is there because nine ones after a rest look the same as nine zeros, and a reader has to find the phase. The first half of that bit can be up to one cycle of the field short.

To change the identifier, write the new one to **another** place and send its address. The frame that is on the wire goes to its end, the next one is the new tag. No bit is lost between them. Do not write into the three words that are in use. If the address comes in the last bits of a frame, one more old frame goes out.

There are no answers and no errors. The program sends nothing to the host.

## Limits

- The output moves 50 to 90 ns after the rising edge of the field clock.
- If the field stops, the output keeps its level, and the stream goes on where it was when the field comes back.
- A cleared run bit releases the output at once. After `run` the program waits for an identifier again.
