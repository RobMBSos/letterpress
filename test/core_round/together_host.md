# UART, SPI controller and I2C controller at once: the plan

One load, four threads, all three at the same time. The programs are those of `tools/core`, unchanged, and their host notes hold. This page only says where each one gets its place. `bench_together.py` uses this plan.

## Pins

| Pin | Use | Outside |
|---|---|---|
| P0, P1, P2 | SCK, MOSI, MISO | |
| P3, P4, P5 | three selects | a pull-up each |
| P6, P7 | SCL, SDA | a pull-up each |
| P8 in, P8 out | RXD, TXD | |
| P9 in, P9 out | CTS#, RTS# | CTS# to low if it is not used |
| P10 to P13 | free | |

The I2C program has SCL and SDA on P0 and P1 if nobody says otherwise. SPI is there, so I2C moves.

## Threads and program memory

| Thread | Program | Words by the notes |
|---|---|---|
| 0 | `uart.sender(9, 9, rx_base=64)` | 108 |
| 1 | `uart.receiver(8, 9)` | 90 |
| 2 | `spi.controller(selects=(3, 4, 5))` | 135 |
| 3 | `i2c.controller(scl=6, sda=7, thread=3, base=192)` | 120 |
| | the loader that all share | 7 |

That is 460 of 512 words. Without flow control the UART is `uart.sender()` and `uart.receiver()`, 58 and 79 words. Then P9 is free, and all together is 399 words.

At 2 Mbaud and more together with the others use flow control. The port of the host is too slow there, and without RTS# received bytes can be lost.

## Data memory

| Words | Use |
|---|---|
| 0 to 63 | page of the UART sender |
| 64 to 127 | page of the UART receiver |
| 128 to 191 | first page of SPI |
| 192 to 250 | page of I2C |
| 251 to 254 | two orders for the UART sender, two words each: the address of a block and its count. 255 is free |
| 256 to 511 | ring of the UART receiver, a multiple of 256 |
| 512 to 575 | second page of SPI |
| 576 to 767 | two blocks of 96 words that the UART sends |
| 768 to 895 | two blocks of 64 words for SPI, 32 values each |
| 896 to 1023 | two lists of 64 words for I2C |

Two of each, so that the host fills one while the chip works on the other.

## What the host does

1. Load the four programs, write the pages, set the run bits to 15, wait 25 us and two bit times of the UART.
2. Set the interrupt mask (control word 2) to 13. The pin rises when thread 0, 2 or 3 has a word. Then read the status once, and the mailbox. This costs less than asking again and again.
3. UART out: write the frames of a block, then its order at 251 or 253, and wait until the mailbox of thread 0 is empty. Then send only that place, one word. One block works and one may wait. Read the reply to the older one before the next is sent, and leave the block and its order alone until then.
4. UART in: read the count at 125 at least every 200 characters, then the new words of the ring. With flow control write the new limit to 127, wait until the mailbox of thread 0 is empty, and send ffff there. Orders and other traffic may come in between.
5. SPI: one page for each target. A page that is still right does not have to be written again. While one block is on the wires, write the next one.
6. I2C: the place of the next list can wait in the mailbox while the chip works on the list before.
7. Look at control word 3 now and then. Bit 1 says that a word came to a full mailbox and is lost. With flow control look at word 62 too: if it is not 0, the UART sender has refused a third order. The note of the UART says how to go on.

## To change one while the others go on

Let it end what it does, then clear its run bits only. Control word 0 has the bits of all threads, so keep a copy of it. Write the new page and set the bits again.

* UART: bits 0 and 1 together, both pages.
* SPI: a new target, mode, width or clock is only a new page. There is no need to stop.
* I2C: the page has the rate, but the time that the bus has to be free is in the program. Load it for the slowest rate that will be used. At a faster one the pause between two lists is then some microseconds longer.
