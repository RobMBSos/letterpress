# Jane Street protocol emulator ASIC competition

Source: https://blog.janestreet.com/protocol-emulator-asic-competition/ (read 2026-12-15)

- Goal: an open-source, general-purpose protocol emulator ASIC. It must be reprogrammable after fabrication to support protocols it was not designed for. Not a UART block plus an SPI block plus an I2C block.
- Start with UART, SPI (modes 0-3), I2C (100 and 400 kHz). Stretch: low-speed USB, 10 Mbit Ethernet. Also named: JTAG, SWD, PS/2, CAN.
- Concurrent protocols, and both controller and target roles, are a plus. For USB and Ethernet, the more line coding, CRC and clock recovery the chip does itself, the better.
- Process: IHP CMOS5L 130 nm through Tiny Tapeout (template TinyTapeout/ttihp-verilog-template, main branch). 1.2 V only.
- Area: up to 8x4 tiles, about 202 x 155 um each, about 1.0 mm2. Roughly 1K logic cells per tile. They favour designs that make the most of the area.
- IHP SRAM macros allowed, more than one (example: TinyTapeout/ttihp-cmos5l-sram-example, walkthrough https://kdp1965.github.io/ihp-um-janestreet-prism/ihp_sram_macro.html). It needs the ExtendPowerStripes step. Magic DRC may be non-fatal inside the macro.
- Pins: 8 in, 8 out, 8 bidirectional, clock and rst_n. About 10 ns round trip through pads and mux, about 66 MHz maximum output. 60 MHz clock confirmed from the demo board, within about 100 ppm, 50% duty.
- State is lost when the design is deselected, so the program is reloaded by the host (RP2350 on the demo board).
- Submit: public repository with RTL, tests, passing GDS and precheck from the Tiny Tapeout flow, architecture and instruction set documentation, assembler or toolchain with example programs, and a verification write-up. AI use is allowed and must be described.
- Judging: no fixed weights. Flexibility first, then protocols shown, anything unique the architecture makes possible, how it was designed and verified, and heavily the write-up.
- Around four designs are taped out. One entry per team.
- Deadline: 2027-01-18 23:59 Anywhere on Earth. Tiny Tapeout shuttle in March 2027.
