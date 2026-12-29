#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The pool of the public draw: every protocol decoder of sigrok, in or out, with the reason.

The list is the one that `sigrok-cli -L` prints in the image letterpress-sigrok (libsigrokdecode 0.5.3).
We did not choose it. docs/DRAWN.md has the rules, and both files were published before the random number
of the draw existed. Nothing here says how the chip could speak a protocol.

    python3 test/pool.py "<seed>" [count]       the protocols that a seed draws, in order, 10 if not given
    python3 test/pool.py                        the whole table
    python3 test/pool.py --check                compares the table with sigrok-cli, inside the image
"""

import hashlib
import re
import subprocess
import sys
from pathlib import Path

# Why a decoder is out. There is no other reason, and "the chip cannot do it" is not one.
OUT = {
    "content": "decodes what is inside the protocol of another decoder: a device on a bus, or a layer above",
    "helper": "analysis or a helper, not a protocol",
    "spoken": "the chip speaks it already (tools/programs.py, tools/taught.py)",
    "begun": "we begin work on it now, so it would not be fair",
    "copy": "a copy of other entries of the pool",
}

# What we expect of a protocol in the pool, written before the draw. It decides nothing.
EXPECT = {
    "open": "we see no limit of pins or speed that rules it out",
    "part": "we expect a part of it at best",
    "no": "we expect that it does not fit",
}

# name in sigrok: (one of EXPECT if it is in the pool or one of OUT if not, long name in sigrok, note)
TABLE = {
    "ac97": ("part", "Audio Codec '97",
             "the codec makes the clock, 12.288 MHz, and takes the data of the controller half a period after they may change. "
             "That is 2.4 clocks of the chip, and an input alone passes two flip-flops. The side of the codec has no such limit"),
    "ade77xx": ("content", "Analog Devices ADE77xx", "SPI"),
    "adf435x": ("content", "Analog Devices ADF4350/1", "SPI"),
    "adns5020": ("content", "Avago ADNS-5020", "SPI"),
    "am230x": ("open", "Aosong AM230x/DHTxx/RHTxx", ""),
    "amulet_ascii": ("content", "Amulet LCD ASCII", "UART"),
    "arm_etmv3": ("content", "ARM Embedded Trace Macroblock v3", "UART"),
    "arm_itm": ("content", "ARM Instrumentation Trace Macroblock", "UART"),
    "arm_tpiu": ("content", "ARM Trace Port Interface Unit", "UART"),
    "atsha204a": ("content", "Microchip ATSHA204A", "I2C"),
    "aud": ("open", "Advanced User Debugger", ""),
    "avr_isp": ("content", "AVR In-System Programming", "SPI"),
    "avr_pdi": ("open", "Atmel Program and Debug Interface", ""),
    "can": ("spoken", "Controller Area Network", ""),
    "cc1101": ("content", "Texas Instruments CC1101", "SPI"),
    "cec": ("begun", "HDMI-CEC", ""),
    "cfp": ("content", "100 Gigabit C form-factor pluggable", "MDIO"),
    "counter": ("helper", "Edge counter", "counts edges"),
    "dali": ("begun", "Digital Addressable Lighting Interface", ""),
    "dcf77": ("open", "DCF77 time protocol", "one telegram takes a minute"),
    "dmx512": ("begun", "Digital MultipleX 512", ""),
    "ds1307": ("content", "Dallas DS1307", "I2C"),
    "ds2408": ("content", "Maxim DS2408", "1-Wire"),
    "ds243x": ("content", "Maxim DS2432/3", "1-Wire"),
    "ds28ea00": ("content", "Maxim DS28EA00 1-Wire digital thermometer", "1-Wire"),
    "dsi": ("open", "Digital Serial Interface", ""),
    "edid": ("content", "Extended Display Identification Data", "I2C"),
    "eeprom24xx": ("content", "24xx I²C EEPROM", "I2C"),
    "eeprom93xx": ("content", "93xx Microwire EEPROM", "Microwire"),
    "em4100": ("open", "RFID EM4100", ""),
    "em4305": ("open", "RFID EM4205/EM4305", ""),
    "enc28j60": ("content", "Microchip ENC28J60", "SPI"),
    "flexray": ("part", "FlexRay",
                "10 Mb/s is six clocks for a bit, so frames are open. A whole node also keeps the common time of the "
                "network on two channels, and we do not expect that"),
    "gpib": ("part", "General Purpose Interface Bus",
             "16 wires. A controller that talks and listens drives 8 data wires and 7 others (ATN, REN, IFC, DAV, EOI, "
             "NRFD, NDAC). The chip has 14 outputs. One role in one direction may fit"),
    "graycode": ("open", "Gray code and rotary encoder", ""),
    "guess_bitrate": ("helper", "Guess bitrate/baudrate", "measures a UART"),
    "hdcp": ("content", "HDCP over HDMI", "I2C"),
    "i2c": ("spoken", "Inter-Integrated Circuit", ""),
    "i2cdemux": ("helper", "I²C demultiplexer", "sorts what the I2C decoder read"),
    "i2cfilter": ("helper", "I²C filter", "sorts what the I2C decoder read"),
    "i2s": ("open", "Integrated Interchip Sound", ""),
    "iec": ("open", "Commodore bus", ""),
    "ieee488": ("copy", "IEEE-488 GPIB/HPIB/IEC", "reads the same two buses as gpib and iec, which are both in the pool"),
    "ir_nec": ("begun", "IR NEC", ""),
    "ir_rc5": ("open", "IR RC-5", ""),
    "ir_rc6": ("open", "IR RC-6", ""),
    "jitter": ("helper", "Timing jitter calculation", "measures two signals"),
    "jtag": ("spoken", "Joint Test Action Group (IEEE 1149.1)", ""),
    "jtag_ejtag": ("content", "Joint Test Action Group / EJTAG (MIPS)", "JTAG"),
    "jtag_stm32": ("content", "Joint Test Action Group / ST STM32", "JTAG"),
    "lin": ("begun", "Local Interconnect Network", ""),
    "lm75": ("content", "National LM75", "I2C"),
    "lpc": ("no", "Low Pin Count",
            "the clock of the bus is 33 MHz, so a bit lasts 1.8 clocks of the chip, and a letter lasts at least two. "
            "Pins are not the limit. With a slower clock a part may fit"),
    "maple_bus": ("open", "SEGA Maple bus", ""),
    "max7219": ("content", "Maxim MAX7219/MAX7221", "SPI"),
    "mcs48": ("open", "Intel MCS-48", "the processor drives 14 wires, as many as the chip has"),
    "mdio": ("begun", "Management Data Input/Output", ""),
    "microwire": ("open", "Microwire", ""),
    "midi": ("content", "Musical Instrument Digital Interface", "UART"),
    "miller": ("open", "Miller encoding", ""),
    "mlx90614": ("content", "Melexis MLX90614", "I2C"),
    "modbus": ("begun", "Modbus RTU over RS232/RS485", ""),
    "morse": ("open", "Morse code", ""),
    "mrf24j40": ("content", "Microchip MRF24J40", "SPI"),
    "mxc6225xu": ("content", "MEMSIC MXC6225XU", "I2C"),
    "nes_gamepad": ("content", "Nintendo Entertainment System gamepad", "SPI"),
    "nrf24l01": ("content", "Nordic Semiconductor nRF24L01(+)", "SPI"),
    "nunchuk": ("content", "Nintendo Wii Nunchuk", "I2C"),
    "onewire_link": ("spoken", "1-Wire serial communication bus (link layer)", ""),
    "onewire_network": ("content", "1-Wire serial communication bus (network layer)", "1-Wire"),
    "ook": ("open", "On-off keying", ""),
    "ook_oregon": ("content", "Oregon Scientific", "on-off keying"),
    "ook_vis": ("helper", "On-off keying visualisation", "draws what the decoder of on-off keying read"),
    "pan1321": ("content", "Panasonic PAN1321", "UART"),
    "parallel": ("open", "Parallel sync bus", ""),
    "pca9571": ("content", "NXP PCA9571", "I2C"),
    "ps2": ("spoken", "PS/2", ""),
    "pwm": ("open", "Pulse-width modulation", ""),
    "qi": ("open", "Qi charger protocol", ""),
    "rc_encode": ("open", "Remote control encoder", ""),
    "rfm12": ("content", "HopeRF RFM12", "SPI"),
    "rgb_led_spi": ("content", "RGB LED string decoder (SPI)", "SPI"),
    "rgb_led_ws281x": ("spoken", "RGB LED string decoder (WS281x)", ""),
    "rtc8564": ("content", "Epson RTC-8564 JE/NB", "I2C"),
    "sda2506": ("open", "Siemens SDA 2506-5", ""),
    "sdcard_sd": ("open", "Secure Digital card (SD mode)", "the host chooses the clock, up to 25 MHz. We expect a slower one"),
    "sdcard_spi": ("content", "Secure Digital card (SPI mode)", "SPI"),
    "seven_segment": ("open", "7-segment display", ""),
    "signature": ("helper", "Signature analysis", "computes the number that a HP 5004A shows for any signal"),
    "spdif": ("begun", "Sony/Philips Digital Interface Format", ""),
    "spi": ("spoken", "Serial Peripheral Interface", ""),
    "spiflash": ("content", "SPI flash/EEPROM chips", "SPI"),
    "ssi32": ("content", "Synchronous Serial Interface (32bit)", "SPI"),
    "st7735": ("content", "Sitronix ST7735", "SPI with one more wire. Its decoder reads the wires itself"),
    "stepper_motor": ("open", "Stepper motor position / speed", ""),
    "swd": ("spoken", "Serial Wire Debug", ""),
    "swim": ("open", "STM8 SWIM bus", ""),
    "t55xx": ("open", "RFID T55xx", ""),
    "tca6408a": ("content", "Texas Instruments TCA6408A", "I2C"),
    "tdm_audio": ("open", "Time division multiplex audio", ""),
    "timing": ("helper", "Timing calculation with frequency and averaging", "measures the time between edges"),
    "tlc5620": ("open", "Texas Instruments TLC5620", ""),
    "uart": ("spoken", "Universal Asynchronous Receiver/Transmitter", ""),
    "usb_packet": ("content", "Universal Serial Bus (LS/FS) packet", "USB"),
    "usb_power_delivery": ("begun", "USB Power Delivery", ""),
    "usb_request": ("content", "Universal Serial Bus (LS/FS) transaction/request", "USB"),
    "usb_signalling": ("spoken", "Universal Serial Bus (LS/FS) signalling", "low speed"),
    "wiegand": ("open", "Wiegand interface", ""),
    "x2444m": ("content", "Xicor X2444M/P", "SPI"),
    "xfp": ("content", "10 Gigabit Small Form Factor Pluggable Module (XFP)", "I2C"),
    "z80": ("no", "Zilog Z80 CPU",
            "8 data wires, 16 of address and 5 of control. The address alone is more than the 14 outputs or the 13 inputs "
            "of the chip. Cycles without an address may fit"),
}  # fmt: skip

POOL = [name for name, (verdict, _, _) in TABLE.items() if verdict in EXPECT]


def draw(seed, count=10):
    """The names of the pool in the order of SHA-256 of the seed, a new line and the name, all in UTF-8.
    So the order depends on the seed and the names only, and any other tool can repeat it."""
    return sorted(POOL, key=lambda name: hashlib.sha256(f"{seed}\n{name}".encode()).hexdigest())[:count]


def check(decoders="/usr/share/libsigrokdecode/decoders"):
    """What is wrong with the table when sigrok itself is asked: names, long names, and what each decoder reads.
    That last one comes from its source, because `sigrok-cli -P cc1101 --show` crashes in this version."""
    text = subprocess.run(["sigrok-cli", "-L"], capture_output=True, text=True, check=True).stdout
    listed = dict(re.findall(r"^  (\S+) +(.*)$", text.split("Supported protocol decoders:")[1], re.M))
    faults = [f"{name}: in one list only" for name in sorted(listed.keys() ^ TABLE.keys())]
    for name in sorted(listed.keys() & TABLE.keys()):
        verdict, long, _ = TABLE[name]
        if listed[name] != long:
            faults.append(f"{name}: sigrok calls it '{listed[name]}'")
        source = (Path(decoders) / name / "pd.py").read_text()
        wires = re.search(r"^    inputs\s*=\s*\[(.*)\]", source, re.M)[1] == "'logic'"
        if verdict in EXPECT and not wires:
            faults.append(f"{name}: in the pool, but it does not read wires")
        if verdict == "content" and wires and name != "st7735":
            faults.append(f"{name}: out as the content of another protocol, but it reads wires")
    return len(listed), faults


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        size, wrong = check()
        print("\n".join([*wrong, f"{size} decoders in sigrok, {len(TABLE)} in the table, {len(POOL)} in the pool, {len(wrong)} faults"]))
        sys.exit(bool(wrong))
    elif len(sys.argv) > 1:
        for number, drawn in enumerate(draw(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 10), 1):
            print(f"{number:3}  {drawn:<14} {TABLE[drawn][1]}")
    else:
        for name, (verdict, long, note) in TABLE.items():
            print(f"{'pool' if verdict in EXPECT else 'out':<5}{verdict:<8} {name:<19} {long}{': ' + note if note else ''}")
