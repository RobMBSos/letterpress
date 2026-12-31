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
  up in units of 16 chip clocks with a guard tick. SCK uses four ticks,
  rate = floor(65536 / ceil(15000000/hz)), with 65536 encoded as 0.
  Request 1 kHz..15 MHz. Only SCK inside a word runs at this rate.
* At 15 MHz all modes and orders passed 0, 6 and 20 ns MISO delays.
  With minimum settings, measured lead 1.400..1.484 us and tail
  1.150..1.301 us for 8 bits. With 10 us requested at 3 MHz over
  4..32 bits, lead 11.067..12.968 us, tail 11.200..11.418 us.
  Idle includes host time and teaching the next configuration. With
  preloaded one-byte buffers, three chip.send calls and chip.receive,
  minimum and 10 us idle requests gave 41.737 and 51.271 us respectively.

## Generic target, one thread

* Load spi.target(style="stream", cs=3) on thread 0. Write
  spi.target_config(mode=0, sck=0, mosi=1, miso=2, cs=3) at DATA 0.
  Prepare rings and tables before run(1). Stop and restart to change
  mode. All styles take whole bytes. A trailing partial byte is dropped.
* Preload DATA 768..1023 with spi.outgoing(values,lsb=False), one byte
  in each high half. Each completed byte advances both 256-entry rings,
  also across selects. DATA 59 counts completed bytes modulo 65536,
  DATA 60 counts selects ended. Read RX at 512..767 with spi.incoming(
  words,lsb=False), low byte only. For LSB-first reverse bytes on host
  both ways. Refill and drain the consumed half every 128 bytes by DMA.
  Service before wrap. The first TX byte is fetched before select.
* "receive" leaves MISO off. "stream" transmits the TX ring. "command"
  replaces byte 2 with a lookup by byte 1, "delayed" replaces byte 3.
  For these write spi.answers(table,lsb=False) at 256, one high byte
  per opcode. With LSB first reverse both index and value.
* Use 500 kHz, lead and tail ≥1 us, idle ≥2 us. Programs
  for receive, stream, command and delayed use 27/31/44/60
  words plus loader. Mode 0 passes 1500/1000/1000/750 kHz,
  first failures 1750/1250/1250/1000. At 500 kHz shortest lead
  200/400/400/400 ns and idle 750 ns in each case on a 50 ns grid.
  Above the limit MISO may remain enabled. Do not share at those rates.

## 512-byte W25Q-style target, separate image

* Load spi.flash(cs=3, flag=0) and spi.worker(flag=0) on threads 0
  and 1 (150 and 33 words plus loader). At DATA 0 write
  spi.flash_config(mode=0, jedec=b'\xef\x40\x14', ident=b'\xef\x13').
  Write DATA 512..1023 with initial low bytes, then run(3). Read back
  there after BUSY clears. DATA 59 is status (BUSY 1, WEL 2), 60..61
  work arguments, 64..67 identity, 256..511 private page buffer.
* Use mode 0 or 3, 250 kHz, lead, tail and idle ≥2 us. Commands
  9F, 90, 05, 03, 0B, 06, 04, 02 and 20. Upper address bits ignored.
  20 erases the entire 512 bytes. BUSY lasts at least about 136 us,
  longer for large writes. No flash retention on power loss.
* In mode 0 sweeps in kHz, 9F passed 625 failed 750,
  05 passed 1000 failed 1250, 03 passed 625 failed 750, 0B passed
  500 failed 625. Use the lower common clock for command sequences.


## Repeat the pin checks

```
tools/box.sh "cd test && export CORE_SEED=core-1 && make -j1 SIM=verilator COCOTB_TEST_MODULES=core_round.own_spi COCOTB_TEST_FILTER=controller"
```

Set LONG=5000 in the export for the long controller case. Other filters
are gaps, target (SCK=500000), ring, flash (PAGE=256), selects and
limits. For flash limits export SWEEP=0x9f,0x5,0x3,0xb and
SCK=250000,500000,625000,750000,875000,1000000,1250000.
