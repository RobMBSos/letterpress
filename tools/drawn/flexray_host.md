# FlexRay: host interface

Program: `tools/drawn/flexray.py`. Channels A and B, each sends and receives, both at the same time. All four threads and voices: threads 0 and 1 are the channels, threads 2 and 3 check the sum of the header for them. 410 words of program with the loader at 10 Mbit/s, 413 at 5 and 2.5 Mbit/s. Nothing else fits beside it.

This is the part of a FlexRay controller that makes and reads frames and symbols, and one static slot that follows another node. It is not a whole node, see the end.

## Load

```python
for thread, source, names, data in flexray.parts(speed=10e6):
    for address, words in data.items():
        await chip.write(DATA, address, words)
    await chip.load(thread, source, names)
await chip.run(15)                      # 5 if only channel A was loaded, 10 for only channel B
```

Load into an empty chip and in this order: the first program has code for the second one, at fixed addresses.

| Argument of `parts` | Meaning |
|---|---|
| `speed` | 10e6, 5e6 or 2.5e6 bit/s |
| `pins` | `{"A": (TxD, TxEN, RxD), "B": (TxD, TxEN, RxD)}`. Default A 8, 9, 8 and B 10, 11, 9. One of the two may be missing |
| `start` | Bits of the start sequence that the chip sends: 3, 6, 9, 12 or 15. Default 9, 6 and 3 at 10, 5 and 2.5 Mbit/s |
| `wrong` | `True` gives a program with one mistake. It has to break "CRC24 with channel-specific seed": each channel has the seed of the other one, for sending and receiving |

## Pins

| Pin | Direction | At rest |
|---|---|---|
| TxD | output, driven both ways | high |
| TxEN | output, driven both ways, low while the chip sends | high |
| RxD | input, idle high | |

TxD and TxEN are released before `run`, after a stop, and for less than 1 us before the chip begins to send. P8 to P13 read high while they are released. On P0 to P7 both need pull-ups. While a channel sends, it does not listen.

## Mailboxes

Thread 0 is channel A, thread 1 is channel B.

**Send a frame.** Write the words of `flexray.frame(...)` into the data memory from 780 to 1023 and send their address. The frame goes out about 2 us later. Do not change the words until the answer 0x4000 is there.

`frame(ident, payload=(), cycle=0, preamble=0, null=0, sync=0, startup=0, trail=0, reserved=0, header_crc=None)`: `payload` has an even number of bytes, 0 to 254. `trail` is for a dynamic frame: the low part of the trailing sequence in units of three bits, 0 for a static frame. The function makes the header sum, because the standard (4.2.8) wants it from the host. The chip makes the frame sum. The host has to follow the rules between the fields: startup only with sync, a null frame with zeros. Three words of header, then one word for two bytes, so 780 to 1023 has room for one frame of 254 bytes and some short ones.

**Send a symbol.** Send `flexray.symbol(low, times=1, idle=False)`. Collision avoidance or media test symbol: `symbol(start + 30)`. Wakeup pattern: `symbol(60, times, True)` at 10 Mbit/s, 30 at 5, 15 at 2.5, with 2 to 63 `times`. After every low part it is idle for three times as long.

An order that comes while a frame is on the wire waits until the frame is over. The chip does not look if the bus is free in any other way.

**What comes back.** One word for each event:

| Word | Meaning |
|---|---|
| 0x1000 + address | A whole frame. Address + 0: time of its start. + 1 to + 3: header, as in `frame()`, with the lower byte of the third word zero. + 4 and on: payload |
| 0x2001 | Wrong coding: a byte start sequence, a bit that is none, or a wire that stopped in the middle |
| 0x2002 | The sum of the header is wrong, all the rest is right |
| 0x2003 | The sum of the frame is wrong, or the frame is from the other channel |
| 0x2004 | Wrong frame end |
| 0x2005 | The own slot came while the bus was busy. Nothing was sent |
| 0x3000 + time | The wire was low for so many units of 16 clocks, longer than any start sequence: a symbol. A wire that stays low is reported once in about 270 us, 530 us or 1.1 ms, with a time of about 1000, 2000 or 4000 units |
| 0x4000 | The frame or symbol, or the frame of the own slot, went out |

A box holds one word. If it is still full, the new report is lost and the word at 196 (channel A) or 228 (B) counts it. Each channel has two buffers and changes them after every good frame that it could report. So the contents are safe until the next frame but one is reported. Identifier 0, a startup flag without sync and the reserved bit are not errors for the program: the host sees them in the words.

**One static slot, on the time of another node.** Write six words at 192 + 16 (channel A) or 224 + 16 (channel B), in this order, while the channel is running:

| Word | Content |
|---|---|
| +16 | Identifier of the frame to follow. 0 turns it off |
| +17 | Time from the start of that frame to the start of the own one, in units of 16 clocks |
| +18 | Length of a cycle in units, at most 32767 (8.7 ms) |
| +19 | 0 if the own slot is in the same cycle, 1 if it is in the next one |
| +20 | Address of the own frame, as `frame()` makes it |
| +21 | How many cycles it goes on without the other node, 1 or more |

Every good frame with that identifier sets the time of the slot and the cycle count. The chip then sends the own frame, with the right cycle count in it, and answers 0x4000. Without the other frame it goes on with its own clock for as many cycles as word +21 says, and then stops. The start is about 3.1 to 3.3 us later than word +17 says (measured at 10 Mbit/s with the default start sequence, from the first low bit of one frame to the first low bit of the other). Without the other node the difference of the two clocks adds up from cycle to cycle. In this mode the channel takes no orders between a followed frame and the last slot.

## Limits

- 10 Mbit/s is six clocks for one bit. The chip hears frames with a clock error of 0.15 percent on each side and edges up to an eighth of a bit away. It needs at least three low bits of a start sequence at 10 Mbit/s, two at 5, one at 2.5.
- Idle bits between two frames that are both read: 40 at 10 Mbit/s (4 us), 28 at 2.5 Mbit/s (11 us). With less the second one can be lost. After a frame that the chip itself has sent: 44 at 10 Mbit/s, 28 at 5 and 2.5 (these three numbers are from the Python model of the chip).
- At 10 Mbit/s the low bit of the frame end is not checked, only the high one. A frame with "11" there and right sums is reported as good. The other speeds check both.
- A start in the middle of a frame: the chip waits for eleven idle bits first. It reports nothing about that frame.

## What is missing for a node

- Startup and wakeup as procedures: the chip sends and hears the symbols and frames for them, but has no states for them. The host would have to do that.
- Clock correction: it follows one node. The standard takes the middle of up to 15 nodes, and corrects offset and rate.
- More than one static slot in a cycle on each channel, minislot counting, the symbol window. The host chooses the length of a trailing sequence, and not the action point of a minislot.
- Reasons, in numbers of this chip: a thread sees time in steps of 16 clocks, 0.267 us. The standard has microticks of 0.0125 to 0.05 us, and takes 11.7 us as the worst precision of a cluster. Its formula (B.4.1.2, 2.5 us of propagation delay) gives 41 us for steps of 0.267 us with the drift damping of 5 microticks that it calls enough, and 14 us even with none. All four threads and voices are in use, and 102 words of program are left at 10 Mbit/s, 99 at 5 and 2.5.
