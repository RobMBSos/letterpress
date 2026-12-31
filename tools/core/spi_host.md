# SPI host interface

Use `from core import spi` and chip.DATA and chip.MAILBOX as spaces 1
and 2. Clock 60 MHz. Defaults P0 SCK, P1 MOSI, P2 MISO, P3 select.
A target listens on sampling edges and advances its output after the
sample. CS rising releases MISO and ends the voice. External pull-ups
on selects keep them inactive during setup. Allow 25 us after run.
Use broken=True on config, target_config or flash_config for a bad image.

## Controller, 135 program words plus shared loader

```python
await chip.load(0, spi.controller(selects=(3, 4, 5)))
await chip.run(1)
cfg = spi.config(mode=0, bits=8, lsb=False, hz=15000000, select=0,
                 lead=0, tail=0, idle=0, sck=0, mosi=1, miso=2)
await chip.write(DATA, 0, cfg)
await chip.send(0, 0)
await chip.write(DATA, 64, spi.pack([0x9f, 0, 0, 0]))
await chip.send(0, 64)
await chip.send(0, 4)
assert await chip.receive(0) == 72
answer = spi.unpack(await chip.read(DATA, 64, 8))
```

* For each select send the address of a 64-word configuration. Then send
  [buffer, count] pairs. Poll before each mailbox word. Count is positive. Set buffer bit
  15 on every block except the last. Each reply is buffer+2*count,
  including bit 15. Read the buffer after reply. Only the last block
  raises select. Refill and read in bursts by host SPI DMA. The clock
  pauses between words. Keep the configuration and active block separate.
* spi.pack(values,bits,lsb) gives two words per value, high word first.
  Left align MSB-first TX, right align LSB-first TX. spi.unpack(words,
  bits,lsb) reverses this for RX, which arrives right aligned for MSB
  first, left for LSB. Use 4..32 bits. To change width under select,
  update cfg[63] to bits-3 between blocks. Select is an index 0..2.
* Set lead, tail, idle in ns. Each waits at least half a clock, rounded
  up in units of 16 chip clocks with a guard tick. Request 1 kHz..15 MHz.
  q = ceil(15000000/hz). Use n=8 ticks per bit when CPHA=0 and q does
  not divide 65536 (3 ticks setup), otherwise n=4. Inside a word SCK
  averages 60 MHz × floor(16384 n/q)/(65536 n), ±1 chip clock per bit.
* At 15 MHz all modes and orders passed 0, 6 and 20 ns MISO delays.
  With minimum settings, measured lead 1.400..1.484 us and tail
  1.150..1.301 us for 8 bits. With 10 us requested at 3 MHz over
  4..32 bits, lead 11.067..13.002 us, tail 11.167..11.418 us.
  Idle includes host time and teaching the next configuration. With
  preloaded one-byte buffers, three chip.send calls and chip.receive,
  minimum and 10 us idle requests gave 41.737 and 51.271 us respectively.

## Generic target

* Load spi.target(style="stream", cs=3) on thread 0. Write
  spi.target_config(mode=0, sck=0, mosi=1, miso=2, cs=3) at DATA 0.
  Also load spi.guard(cs=3, miso=2) on thread 3. This higher priority
  voice masks MISO on deselect, even if a command races the CS edge.
  Prepare rings before run(9). Stop and restart to change mode.
* Preload TX at 768..1023 with spi.outgoing(values,lsb=False), one byte
  in each high half. Read RX at 512..767 with spi.incoming(words,lsb=False).
  Reverse bytes on host for LSB first. Advance both rings across selects.
  DATA 59 counts completed words modulo 65536, 60 counts selects ended.
  Refill and drain the consumed half every 128 words. TX prefetches one
  ahead. Ignore partial bytes. At 4 MHz use packed DMA for long bursts.
* "receive" leaves MISO off. "stream" transmits the TX ring. "command"
  substitutes byte 2 by a lookup on byte 1, "delayed" substitutes byte 3.
  Write spi.answers(table,lsb=False) at 256 for these last two.
* "packed" uses two bytes per ring word, high byte first on TX and RX.
  Each select starts a fresh word. An odd last byte uses the high half.
  DATA 62 and 63 record the end word count and select count of the last
  odd transfer. Allow 4 us idle for realignment after partial words.
* Use 1 us lead, half a period tail, 2 us idle or longer. All modes
  passed 4 MHz receive, stream, delayed and packed, 1.25 MHz command.
  Code 30/36/68/54/53 words respectively plus guard 9 and loader 7.
  At 500 kHz the shortest leads for receive/stream/command/delayed
  were 200/300/300/300 ns, idle 600/1500/1300/1400 ns, steps of 50 ns.
* Crossed tests in MHz, pass/first failure for receive and stream/delayed
  respectively, gave 8.5 pass and 5.5/6 in modes 0 and 2, 4/4.5 for both
  in modes 1 and 3. Use 4 across modes. Mode 0 command gave 1.375/1.5.

## 512-byte W25Q-style target, separate image

* Load spi.flash(cs=3, flag=0), spi.worker(flag=0), spi.guard() on
  threads 0, 1 and 3 (165, 33 and 9 words plus loader). At DATA 0 write
  spi.flash_config(mode=0, jedec=b'\xef\x40\x14', ident=b'\xef\x13').
  Write DATA 512..1023 with initial low bytes, then run(11). Read back
  after BUSY clears. DATA 59 is status (BUSY 1, WEL 2), 60..61 work
  arguments, 64..67 identity, 256..511 private page buffer.
* Use mode 0 or 3, 500 kHz, lead and idle ≥2 us, tail ≥1 us. Commands
  9F, 90, 05, 03, 0B, 06, 04, 02 and 20. Upper address bits ignored.
  20 erases all 512 bytes. Status stays 3 during work (≥136 us), then 0.
  05 refreshes each byte. 90 repeats the ID pair in address bit 0 order.
  9F repeats its triple. Reads wrap at 512, programs within a 256-byte page.
* Mode 0 pass/first failure in kHz for 9F, 05, 03 and 0B respectively
  were 1000/1250, 1250/1375, 1250/1500 and 6000/6500. These are sample
  points, sensitive to clock phase.

Run tools/box.sh "cd test && export CORE_SEED=core-1 SCK=4000000 && make -j1 SIM=verilator COCOTB_TEST_MODULES=core_round.own_spi COCOTB_TEST_FILTER=ring"
Use filters packed_ends, target (STYLE=stream CUTS=1), flash (SCK=500000
PAGE=256 WRAP=520), controller (LONG=5000), gaps, selects or limits (comma lists
SWEEP=0x9f,0x5,0x3,0xb and SCK=500000,1000000,1250000,1500000).
