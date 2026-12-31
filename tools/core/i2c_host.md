# I2C: host interface

Program: `tools/core/i2c.py`, UM10204 rev. 7. Each role is one thread and one voice.

| Role | Words of program | Data memory |
|---|---|---|
| controller | 120 | 59, and the list of each order |
| target | 67 | 60, and 256 (or less) for its registers |
| the loader that all programs share | 7 | |

## Load

```python
for thread, source, names, data in i2c.controller(scl=0, sda=1, thread=0, speed=400e3) + i2c.target(0x50, scl=2, sda=3, thread=1):
    for address, words in data.items():
        await chip.write(DATA, address, words)
    await chip.load(thread, source, names)
await chip.run(0b11)
```

A thread is ready 20 us after `run`. Before that it hears nothing and does not touch the wires. SCL and SDA have to be two of P0 to P7, each with a pull-up. The chip only pulls low. The controller and the target of one chip can not share a pair of pins.

| Argument | Role | Meaning |
|---|---|---|
| `scl`, `sda`, `thread` | both | pins, thread 0 to 3 |
| `base` | both | place of the 59 or 60 words, default 64 x thread |
| `speed` | controller | clocks of SCL in a second, any number up to 1e6. The times of table 11 hold for 100e3, 400e3 and 1e6 |
| `limit` | controller | seconds that one byte may take with all stretching, default 0.008, at most 0.0087 |
| `patience` | controller | seconds that it waits for a wire that is held low before a START, default 0.025 |
| `address` | target | 7 bits. Later: write `i2c.own(address)` to data word `base + 59` at any time |
| `place`, `size` | target | the registers: a multiple of 256 in data memory, and a power of two up to 256 |
| `registers` | target | first contents, the rest is 0 |
| `broken` | both | the program with a mistake: SDA of a zero rises together with SCL. The target does not look at the lowest bit of the address that it hears and takes it as 0: with an even address of its own it answers to the next one too, with an odd one to none |

## Controller

An order is a list in data memory. Write it anywhere, then send its place (0 to 1023) to the mailbox of the thread. `i2c.order(...)` makes the list from parts `(address, bytes or None, how many to read)`. Each part begins with a START, or a repeated START, and one STOP ends the list.

| Wanted | Call |
|---|---|
| write | `order((0x50, [7, 1, 2], 0))` |
| only look if somebody answers | `order((0x50, [], 0))` |
| read | `order((0x50, None, 16))` |
| write, repeated START, read | `order((0x50, [7], 16))` |
| ten bit address | `order((0x400 + 0x2A5, [7], 16))` |

The list, for a host in C: number of bytes to send, then those bytes with the address first, each as `byte << 7 | 0x40`. Then the number of bytes to read, then as many words for them. Then the next START in the same way, or a 0. The bytes that are read are in [7:0] of their words, look at nothing else there. `i2c.received` picks them out. A read needs at least one byte. There is no other limit than the data memory: 256 bytes to write and 256 to read are 519 words.

One word comes back when the wires are free again. Bits [9:0] are a place in the list, bits [14:12] a code, and `i2c.answer(word, list, place)` gives both as `(code, (number of the START, number of the byte))`, where byte 0 is the address.

| Code | Name | Meaning |
|---|---|---|
| 0 | `OK` | done |
| 1 | `NACK` | no acknowledge for that byte. The STOP was sent |
| 2 | `LOST` | another controller won at that byte, also in the acknowledge after the last byte of a read, or in the STOP or repeated START after that byte. Both wires were let go, no STOP. Try again |
| 3 | `STUCK` | a byte took longer than `limit`. Both wires were let go, no STOP |
| 4 | `BUSY` | the bus did not get free. Nothing was sent |

`BUSY` comes after `patience` if a wire is held low, measured 2.04 ms for 2 ms. If it is other traffic that never leaves the bus free, it can take up to 12 times as long. `i2c.CLEAR` (0x8000) in place of a list sends nine clocks with SDA free and a STOP, without looking at the bus, and answers 0x8000, or 0xA000 if SDA is still low after it. Use it when `BUSY` stays and SDA is the wire that is low (3.1.16).

Times, measured with a clock of 59.995 MHz:

| `speed` | fastest clock | mean in long transfers |
|---|---|---|
| 100e3 | 99.8 kHz | 98.3 kHz |
| 400e3 | 397.3 kHz | 377.2 kHz |
| 1e6 | 983.5 kHz | 869.1 kHz |

SCL is low for 9/16 and high for 7/16 of a bit, and it waits until SCL is really high, so a target may stretch at any place. After an acknowledge and between two parts SCL stays low up to 1 us longer, and SDA moves later there (table 11, note 4).

## Target

The first byte of a write is the register, the others go to it and the ones after it. A read begins at the last register + 1, or at the one that was written before a repeated START. After the last register comes the first one. The place stays over a STOP.

- Registers are words at `place`, with the byte in [15:8]. The host reads and changes them at any time.
- Each byte that a controller writes gives one word in the mailbox: the byte in [15:8] and the register in [7:0]. A register that is only chosen gives none.
- If the word before is still in the mailbox, the chip holds SCL low before the acknowledge until the host has read it. That is the only time it stretches, and only the host ends it. The mailbox holds one word, so at 400 kHz there is no stretching if the host reads each word within about 20 us.
- It answers to its own address only: no general call, no ten bit address.
- It never holds SCL low for its own work. SDA moves at most 0.71 us after SCL fell. SCL has to be low for at least 575 ns when it is written and 725 ns when it is read, so 400 kHz is well inside and 1 MHz with its 500 ns is not.

A second controller may hold SDA low where the chip lets it go. The chip looks at it in every one that it sends, in the acknowledge after the last byte of a read, before a repeated START, and in a STOP. In the first three it answers `LOST` and does not touch the wires again. In a STOP it does so if SCL falls again while SDA is still low. If SDA rises late but SCL is still high, that is a complete STOP, and the answer is `OK`. For a STOP or a repeated START the number is that of the byte after the last one that was sent, for a read it is the last byte.

## What is not done

- The controller does not shorten its high time when a second controller pulls SCL low first (3.1.7). Arbitration was tried with a second controller that starts up to 0.2 us later, at 100 and 400 kHz, and up to 0.12 us at 1 MHz.
- If two controllers do the same up to a repeated START and the other one makes it sooner than the chip, which takes about a whole period, the chip does not notice that START. It pulls SDA low in the first bit of the other one, which then loses. The chip can answer `LOST` or `NACK`, and the order has to be tried again.
- A repeated START or a STOP of the chip against a one of the other controller is a case that 3.1.8 forbids. The chip pulls SDA low, and the other one loses.
- High-speed and Ultra Fast mode, and the times that need a real wire: rise, fall and spikes of 50 ns.
