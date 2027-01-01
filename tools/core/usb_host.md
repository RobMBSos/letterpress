# USB at low speed: host interface

Program: `tools/core/usb.py`, USB 2.0 and HID 1.11. A device with endpoint 0 and one interrupt IN endpoint, or a host for one such device that is connected directly. Each role is two threads and one voice.

| Role | Words of program | Data memory |
|---|---|---|
| device | 261 + 32 | 224 from `base`, and the bytes of a reply wherever you like |
| host | 307 + 12 | 104 from `base`, and after it the data of a transfer and 11 words |
| the loader that all programs share | 7 | |

One role on a chip: both together do not fit in 512 words. The host uses the signals 0 and 1.

## Load

```python
for thread, source, names, data in usb.device(plus=0, minus=1, threads=(0, 1), base=0):      # or usb.host(...)
    for address, words in data.items():
        await chip.write(DATA, address, words)
    await chip.load(thread, source, names)
await chip.run(0b11)
```

`plus` and `minus` are two of P0 to P7. The pull-ups and resistors are outside: 1.5 kOhm from D- to 3.3 V at a device, 15 kOhm from both wires to ground at a host. `base` is a multiple of 64. The clock is 60 MHz from a crystal. `broken=True`: the check sum of the data packets is not inverted.

A host in C takes the words from the same functions once (loader, programs, data), keeps them as arrays and writes them over SPI. All places below are data words, counted from `block` = `base` + 64. All bytes are one to a word, in [7:0].

## Device

The chip answers every packet by itself, in 3.6 to 5.7 bits after its end (6.5 allowed). To a SETUP it says ACK, and then NAK until your reply is there. So you have the time of the standard for a reply (50 ms without data, 500 ms for the first data), not of the wire.

A word in the mailbox of either thread means "look": a SETUP, OUT data, a report that was taken, or a reset. Its value means nothing. Then read `block` + 0 to + 71 in one go:

| Place | Name | What |
|---|---|---|
| 0 | SETUPS | [15:8] counts SETUPs (and resets). If it changed there is a new request |
| 1 | COUNT | bytes of OUT data that came after the SETUP |
| 2 | RESETS | counts resets: both wires low for 100 us are one, for 50 us not. The host holds them for 10 ms. If it changed: address 0, no configuration, protocol 1 |
| 3, 4 | NEXT0, NEXT1 | tokens that endpoint 0 and 1 answer to, after the status of this request, if REPLY[1] is set. NEXT1 = 0: endpoint 1 is silent |
| 5, 6 | FROM, LEFT | place and number of the bytes to send |
| 7 | REPLY | [15:8] of SETUPS as you read it, [0] STALL, [1] take NEXT0 and NEXT1 and begin endpoint 1 with DATA0 |
| 8 to 16 | REPORT, READY | up to 8 bytes, and `0x10 + length`, or 0x8000 for STALL |
| 40 or 56 | REQUEST | the 8 bytes of the SETUP: at 56 if SETUPS[8] is 1, else at 40. A first word 0xFF: a reset, no request |
| 72 to 135 | TAKEN | the OUT data, at most 64 bytes. More is answered with STALL |

**Reply** (`usb.reply` makes the words): write the bytes anywhere outside, cut to wLength, then the places 3 to 7 in one write, 7 last. No bytes is the status of a request without data. The chip cuts into packets of 8 and adds the empty one if fewer bytes than asked end in a full packet, because it goes on answering IN until the host sends the status. For a request with OUT data, wait until COUNT is wLength before you reply. STALL may come at once. A reply that is late, for a SETUP that is not the last one any more, has no effect.

**Address and configuration**: give both tokens (`usb.token(address, endpoint)`) and set REPLY[1] for SET_ADDRESS, SET_CONFIGURATION, SET_INTERFACE and CLEAR_FEATURE(halt). The chip takes them when the status was acknowledged.

**Report**: if READY is 0, write the places 8 to 16 in one go. The chip sends it at each poll until it is acknowledged, then clears READY and tells you. With READY 0 it says NAK. `usb.report(data)` gives the 9 words for 0 to 8 bytes, and for `None` those of STALL.

**In Python**, for one SETUP. `usb.Mouse` is an example of the functions behind the device: descriptors, standard requests, GET_REPORT, SET_IDLE for ever, GET and SET_PROTOCOL. Call `mouse.reset()` when RESETS changed.

```python
block = await chip.read(DATA, 64, 72)                         # after a word in the mailbox, with base=0
setup = block[56 if block[usb.SETUPS] & 0x100 else 40 :][:8]  # 80 06 00 01 00 00 12 00: GET_DESCRIPTOR, device, 18 bytes
data, tokens = mouse.request(setup)                           # here the 18 bytes, and None: no token changes
for at, words in usb.reply(block, data, tokens, place=256):   # [(256, the bytes), (3, the five words for 3 to 7)]
    if words:                                                 # 256 is a place in data memory, 3 one in the block
        await chip.write(DATA, at if at == 256 else 64 + at, words)
```

`request` gives `(data, tokens)`. `data` is bytes, cut to wLength, `b""` for a request without data, or `None` for STALL. `tokens` is `None`, or `(token0, token1)` for REPLY[1]. `mouse.now` is the 3 bytes that GET_REPORT answers with. Only your program sets it: it does not follow a report that was written to REPORT or taken by the host.

## Host

Write the order, then one word to the mailbox of the first thread. One word comes back: a code in [15:12] and the bytes that went or came in [11:0]. One order at a time.

| Word | Order |
|---|---|
| `0x8000 + ms` | reset for so many ms (10 or more, 50 at a root port), then 12 frames of 1 ms. ERROR: nobody holds D- high. From then on there is a keep-alive every 1 ms |
| `0` | a control transfer: SETUP, data and status |
| `0x4000` | one poll of the interrupt endpoint |

| Place | Name | What |
|---|---|---|
| 0 | TOKEN | `usb.token(address)` |
| 1 | LENGTH | wLength, and [15] = 1 if the data come to the host |
| 2 | PATIENCE | the order ends on this NAK to the same packet, 1 or more. The chip asks once in a frame of 1 ms, so 2 gives two INs |
| 3 to 10 | SETUP | the 8 bytes. `usb.control(...)` makes the places 0 to 10 |
| 11, 12 | TOKEN1, TOGGLE1 | for polls. Write the token and 0xC3 (DATA0) after SET_CONFIGURATION and CLEAR_FEATURE(halt). The chip keeps the toggle after that |
| 40 and more | DATA | the bytes that go or came |

The codes (`usb.answer(word)` gives `(code, bytes)`): 0 `OK`. 1 `NAK`: a poll without a report, or in a control transfer the PATIENCE-th NAK to one packet. 2 `STALL`: refused. 3 `ERROR`: three times no right answer to one packet. 4 `LONG`: more data than asked.

A poll ends at the first NAK, so call it every 10 ms or as the endpoint descriptor says. After SET_ADDRESS wait 2 ms. A lost or damaged packet is said again in the next frame, three times in all. If a device repeats a report because the ACK was lost, the chip acknowledges it, gives none of its bytes, and asks again in the next frame within the same order. That counts as one of the three tries. So the order ends with OK and the fresh report, or with NAK, STALL, or ERROR after three. An answer may come up to 16 bits late.

## Limits, measured

| | Standard | Device | Host |
|---|---|---|---|
| answer after the end of a packet | 2 to 6.5 bits, host 7.5 | 3.6 to 5.7 | 3.4 to 5.0 |
| wait for an answer | device 16 to 18 bits, host 18 or more | 16.9 to 17.6 | next frame |
| rate of the other side | host 0.05 %, device 1.5 % | 2.5 % right, 3 % errors | 2.5 % right, 3 % errors |
| every edge off by up to | | 119 ns right, 150 ns errors | 119 ns right, 150 ns errors |
| frame, with 59.995 MHz | 1 ms, 500 ns off at most | | 1000.080 us |
| both wires low at an end | 1250 to 1500 ns | 1333 ns | 1333 ns |

## What is not done

Hubs, full speed, bulk and isochronous transfers, a second interrupt endpoint, interrupt OUT. Suspend, resume and remote wakeup, debouncing at the plug, and everything analog: rise times, levels, crossover. The device counts two SETUPs apart, not three: if you read the block later than two more SETUPs, the older request is gone, which is what the standard wants.
