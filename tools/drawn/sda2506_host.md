# SDA 2506: host interface

Program: `tools/drawn/sda2506.py`. It is the controller. One thread, one voice and three pins. 93 words of program with the loader. Other programs can run on the other threads.

## Load

```python
for thread, source, names, data in sda2506.parts(clock=0, data=1, enable=2):
    for address, words in data.items():
        await chip.write(DATA, address, words)
    await chip.load(thread, source, names)
await chip.run(1 << thread)
```

| Argument of `parts` | Meaning |
|---|---|
| `clock`, `data`, `enable` | Pins of Φ, D and /CE. D has to be one of P0 to P7, or P8 to P12 with the input and the output of that number joined by an open drain driver outside |
| `thread`, `base` | Thread 0 to 3, and where its 59 words of data memory are. Default 64 x thread |
| `wrong` | `True` gives a program with one mistake. It has to break "each erase and write takes 10..20 ms": it ends them after 4 ms |
| `hertz` | Clock of the chip, 60e6 |

## Pins

| Pin | Direction | Before `run` and after a stop | At rest |
|---|---|---|---|
| Φ | output, driven both ways | released | low |
| D | open drain, both directions. Needs a pull-up that lifts it within 1 us | released | released, or low after a write until the next operation |
| /CE | output, driven both ways | released. Give it a pull-up on P0 to P7. P8 to P13 read high then | high |

A thread that is stopped in an erase or a write lets /CE go, and the memory then has a byte that is not finished. Before the first operation wait 20 us after `run`.

## Operations

Send `sda2506.request(operation, address)`: operation in [15:8], address 0 to 127 in [6:0], bit 7 is ignored. All operations except 0 need a second word with the byte in [7:0]. The chip does nothing on the wires until it is there.

| Name | Code | On the wires | Answer |
|---|---|---|---|
| `READ` | 0 | Address and control bit (8 clocks), /CE low, 8 clocks | the byte, 0x0000 to 0x00FF, after 0.25 ms |
| `PROGRAM` | 1 | Byte, address and control bit (16 clocks), erase, then write with the word that the memory still has | 0x0100 after 31 ms |
| `PROGRAM_TWICE` | 2 | The same, but the 16 clocks come again before the write | 0x0100 after 31 ms |
| `ERASE` | 3 | 16 clocks, erase. The byte becomes FF | 0x0100 after 15 ms |
| `WRITE` | 4 | 16 clocks, write. It only makes zeros: the result is old byte AND new byte | 0x0100 after 15 ms |

Any other code gives 0xFFFF at once, without a second word and without a signal.

One word for each operation, and the next operation begins when it is read. 0x0100 means that the times are over. The memory has no way to say that it took the byte, so read it back. Without a memory every read gives FF, because of the pull-up.

## Times

A bit is 12.8 us: Φ is low for 3.2 us, high for 3.2 us and low for 6.4 us. D moves only at the beginning of a bit. The chip samples D 6.4 us after Φ fell. Φ, D and the next edge of /CE are at least 5 us from every edge of /CE. An erase and a write last 15 ms from the fall of the start pulse to /CE high. D keeps its level from before /CE falls until after it rises.

## The decoder of sigrok

`sda2506` 0.5.3 waits `int(2.5 * (1e6 / samplerate))` samples after the fall of Φ before it takes a bit of a read. That is the wrong way round: at 1 MHz it looks after 2 us, at 10 MHz after no time at all, and it gets the bit from before. With this program it reads every byte right at 454 kHz to 833 kHz and reads wrong bytes at 400 kHz and at 909 kHz and above. Use 800 kHz or 500 kHz. Commands, addresses, erases and writes are right at all of these rates.
