# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Keeps what the wires of the first chip did during a test, with what the test asked for.

outside.py gives each tape to a protocol decoder of the sigrok project, which we did not write,
and compares what the decoder read with what the test asked the chip to do. TAPES=yes turns it on.

A tape has three bytes for every clock of the chip, 60 million a second. Its channels are
0 to 7 for the shared wires P0..P7, 8 to 15 for the outputs and 16 to 23 for the inputs."""

import json
import os
from pathlib import Path

from cocotb.triggers import Timer

ON = os.environ.get("TAPES") == "yes"
COUNT = [0]


def sent(pin):
    """The channel of a wire that the chip drives."""
    return pin if pin < 8 else pin + 2


def heard(pin):
    """The channel of a wire that the chip listens to."""
    return pin if pin < 8 else pin + 11


def uart(pin, baud, data, **options):
    """Bytes on one wire, as the UART decoder prints them."""
    return {"stack": [["uart", {"rx": pin, "baudrate": baud, **options}]], "show": "uart=rx-data",
            "expect": [f"{byte:02X}" for byte in data]}


def i2c(scl, sda, transfers, open_end=()):
    """Each transfer is a list of (byte, acknowledged), the first byte being the address with its direction.
    The transfers whose numbers are in open_end have no stop: the next one begins with a repeated start."""
    expect, stopped = [], True
    for n, ((first, ok), *rest) in enumerate(transfers):
        way = "read" if first & 1 else "write"
        expect += ["Start" if stopped else "Start repeat", way.capitalize(), f"Address {way}: {first >> 1:02X}", "ACK" if ok else "NACK"]
        for byte, ok in rest:
            expect += [f"Data {way}: {byte:02X}", "ACK" if ok else "NACK"]
        stopped = len(expect) and n not in open_end
        if stopped:
            expect.append("Stop")
    show = "i2c=start:repeat-start:stop:ack:nack:address-read:address-write:data-read:data-write"
    return {"stack": [["i2c", {"scl": scl, "sda": sda}]], "show": show, "expect": expect}


def eeprom(scl, sda, operations, page=8):
    """What the decoder of 24xx memories prints for each operation: the three address pins, then the operation.

    An operation is (pins, "write", pointer, bytes), (pins, "read", pointer, bytes), (pins, "now", byte),
    (pins, "point") for a pointer and nothing more, (pins, "probe") for an address and nothing more,
    or (pins, "nobody"). A random read names its pins twice, once for each start."""
    expect = []
    for pins, kind, *rest in operations:
        named = [f"Address bit {k}: {pins >> k & 1}" for k in (2, 1, 0)]
        expect += named
        if kind == "nobody":
            expect.append("Warning: No reply from slave!")
        elif kind == "probe":
            expect.append("Warning: Slave replied, but master aborted!")
        elif kind == "point":
            pass
        elif kind == "now":
            expect.append(f"Current address read: {rest[0]:02X}")
        else:
            pointer, data = rest
            size = f"addr={pointer:02X}, {len(data)} byte{'s' if len(data) > 1 else ''}"
            what = {"write": ("Byte write", "Page write"), "read": ("Random access read", "Sequential random read")}[kind][len(data) > 1]
            expect += (named if kind == "read" else []) + [f"{what} ({size}): {' '.join(f'{b:02X}' for b in data)}"]
            if kind == "write" and len(data) > page:
                expect.append(f"Warning: Wrote {len(data)} bytes but page size is only {page} bytes!")
            if kind == "write" and len(data) > 1 and pointer // page != (pointer + len(data) - 1) // page:
                expect.append(f"Warning: Page write crossed page boundary from page {pointer // page} to {(pointer + len(data) - 1) // page}!")
    show = "eeprom24xx=address-pin:byte-write:page-write:cur-addr-read:random-read:seq-random-read:warnings"
    return {"stack": [["i2c", {"scl": scl, "sda": sda}], ["eeprom24xx", {"chip": "generic"}]], "show": show, "expect": expect}


def spi(clk, mosi, miso, cs, mode, size, sent, back):
    """Two readings of one bus: the words to the device and the words from it. None is a word that may be anything."""
    wires = {"clk": clk, "mosi": mosi, "miso": miso, "cs": cs, "cpol": mode >> 1, "cpha": mode & 1, "wordsize": size}
    line = lambda word: None if word is None else f"{word:0{size // 4}X}"
    return [{"stack": [["spi", wires]], "show": f"spi={wire}-data", "expect": [line(word) for word in words]}
            for wire, words in (("mosi", sent), ("miso", back))]


def leds(pin, colours):
    """Three bytes for each lamp, in the order of the wire: green, red, blue. The decoder prints red first."""
    lamps = [colours[k : k + 3] for k in range(0, len(colours), 3)]
    return {"stack": [["rgb_led_ws281x", {"din": pin}]], "show": "rgb_led_ws281x=rgb",
            "expect": [f"#{red:02x}{green:02x}{blue:02x}" for green, red, blue in lamps]}


ROM_COMMANDS = {0xCC: "Skip ROM", 0x33: "Read ROM", 0x55: "Match ROM", 0xF0: "Search ROM"}


def one_wire(pin, written=(), read=()):
    """A reset, the bytes to the device and the bytes from it. Nothing written: nobody answered the reset.
    A slot outside the times of the bus adds a warning of the link decoder, so it cannot pass."""
    stack = [["onewire_link", {"owr": pin}], ["onewire_network", {}]]
    show = "onewire_link=warnings:reset:presence:overdrive,onewire_network=text"
    if not written:
        return {"stack": stack, "show": show, "expect": ["Reset", "Presence: false", "Reset/presence: false"]}
    first = f"ROM command: 0x{written[0]:02x} '{ROM_COMMANDS[written[0]]}'"
    rest = [f"Data: 0x{byte:02x}" for byte in [*written[1:], *read]]
    return {"stack": stack, "show": show, "expect": ["Reset", "Presence: true", "Reset/presence: true", first, *rest]}


def ps2(clk, data, keys, wrong=()):
    """Bytes from the device. The ones whose numbers are in `wrong` came with a wrong parity."""
    expect = []
    for k, key in enumerate(keys):
        expect += [f"Data: {key:02x}"] + ["Parity error"] * (k in wrong)
    return {"stack": [["ps2", {"clk": clk, "data": data}]], "show": "ps2=word:parity-err", "expect": expect}


def jtag(tck, tdi, tms, tdo, shifts):
    """Each shift is (register, bits, what went in, what came out). The register is "IR" or "DR"."""
    line = lambda name, wire, value, size: f"{name} {wire}: {value:0{size}b} (0x{value:x}), {size} bits"
    expect = [line(name, wire, value, size) for name, size, went, came in shifts for wire, value in (("TDI", went), ("TDO", came))]
    wires = {"tck": tck, "tdi": tdi, "tms": tms, "tdo": tdo}
    return {"stack": [["jtag", wires]], "show": "jtag=bitstring-tdi:bitstring-tdo", "expect": expect}


def swd(clk, dio, steps):
    """After the line reset and the switch from JTAG, each step is (request, answer), (request, answer, word)
    or (request, answer, word, "wrong parity"), with the names of the decoder: "IDCODE", "W SELECT", "R APc"."""
    expect = ["LINERESET", "JTAG->SWD", "LINERESET"]
    for request, answer, *rest in steps:
        expect += [request, answer]
        if rest:
            parity = bin(rest[0]).count("1") % 2
            expect += [f"0x{rest[0]:08x}"] + [f"{parity}{parity ^ 1}"] * (len(rest) > 1)
    return {"stack": [["swd", {"swclk": clk, "swdio": dio}]], "show": "swd", "expect": expect}


def can(pin, rate, frames):
    """Each frame is (identifier, long, remote, data, check sum as the bits of the standard), acknowledged.
    The decoder warns of an identifier that starts with seven ones, which CAN 2.0 forbids, and of a wrong
    check sum or a broken end of frame. It does not know that a remote frame has no data: after the length
    of a remote frame nothing more is compared ("..."), so that frame must be the last of its tape."""
    expect = []
    for identifier, long, remote, data, check in frames:
        base = identifier >> 18 if long else identifier
        expect += [f"Identifier: {base} (0x{base:x})"] + ["Identifier bits 10..4 must not be all recessive"] * (base >> 4 == 0x7F)
        if long:
            low = identifier & 0x3FFFF
            expect += [f"Extended Identifier: {low} (0x{low:x})", f"Full Identifier: {identifier} (0x{identifier:x})"]
        expect += [f"Remote transmission request: {'remote' if remote else 'data'} frame", f"Data length code: {remote or len(data)}"]
        if remote:
            expect.append("...")
            break
        expect += [f"Data byte {k}: 0x{byte:02x}" for k, byte in enumerate(data)]
        expect += [f"CRC-15 sequence: 0x{int(''.join(map(str, check)), 2):04x}", "ACK slot: ACK"]
    show = "can=id:ext-id:full-id:rtr:dlc:data:crc-sequence:ack-slot:warnings"
    wires = {"can_rx": pin, "nominal_bitrate": int(rate), "sample_point": 80}      # see "acknowledge" in docs/VERIFICATION.md
    return {"stack": [["can", wires]], "show": show, "expect": expect}


USB_PACKETS = ("out in sof setup data0 data1 data2 mdata ack nak stall nyet pre err split ping reserved invalid").split()


def usb(dp, dm, packets):
    """Low speed packets as the decoder names them: "IN ADDR 5 EP 1", "DATA1 [ FF 00 ]", "ACK".
    A wrong check sum or sync adds a line of its own, so it cannot pass."""
    show = "usb_packet=sync-err:crc5-err:crc16-err:" + ":".join("packet-" + name for name in USB_PACKETS)
    stack = [["usb_signalling", {"dp": dp, "dm": dm, "signalling": "low-speed"}], ["usb_packet", {"signalling": "low-speed"}]]
    return {"stack": stack, "show": show, "expect": list(packets)}


def data_packet(pid, data):
    return f"{pid} [ {' '.join(f'{byte:02X}' for byte in data)} ]"


async def start(dut):
    if not ON:
        return None
    Path("tapes").mkdir(exist_ok=True)
    COUNT[0] += 1
    dut.tape.value = COUNT[0]
    await Timer(1, "ns")
    return COUNT[0]


async def stop(dut, number, test, judges):
    """`judges` come from the functions above: which decoders, on which channels, and the lines they must print."""
    if number is None:
        return
    dut.tape.value = 0
    await Timer(1, "ns")
    flat = [judge for item in judges for judge in (item if isinstance(item, list) else [item])]
    Path(f"tapes/{number}.json").write_text(json.dumps({"test": test, "judges": flat}))
