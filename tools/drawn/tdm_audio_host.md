# TDM audio

Put tools/drawn on sys.path and import tdm_audio as t. Reset for each
burst. Set data, programs = t.setup(master, tx, slots, width, frames,
delayed=True). All flags describe the chip. For each i, program in
enumerate(programs), await chip.load(i, program). Write data at DATA 0.
No assembler names needed.

P0 BCK rests high before the burst, P1 LRCK low. The master drives both.
P2 DATA comes from the transmitter. Push-pull, data unspecified outside
the burst. No pull needed except in reset. Master clocks and data share
the bidirectional pins so the data thread can also follow its own clock.
Run mask 3 as master (threads and voices 0,1), 1 as slave (thread and
voice 0). Transmit and receive are separate programs.

- Supply unsigned raw slots in time order, MSB first. For 24 in 32 use
  (sample & 0xffffff) << 8. Write t.pack(slots_in_order, width) at DATA
  128 before run for TX. For RX read frames * slots * width / 16 words
  from DATA 128 after completion and pass them to t.unpack(words, width).
- Frame size 64..512 bits, multiple of 32. Width 16, 24 or 32, at most
  16 slots and 14336 bits per burst. Sample rate must be at least 4 kHz.
  Tested 8x32, 16x16 and 4x24. Delayed inserts one initial dummy clock
  and carries the last bit of each frame into the next LRCK pulse.
  Use delayed=False for left-justified. No gaps between frames.
- Allow 50 us after run. As master send any word to box 1 to begin.
  BCK nominal 1250152.588 Hz, one clock of LRCK high. As slave supply
  1.25 MHz BCK, 50 percent duty. LRCK rises on a fall of BCK, high
  1..size-1 clocks. A partial frame before the first low then high
  of LRCK is ignored. The burst then runs by length without re-lock.
- For either role change incoming data 0..30 ns after falling BCK.
  As slave supply size * frames + int(delayed) rising edges after LRCK
  starts, then a final falling edge to end the last bit. As master the
  chip ends with BCK low. Read 0 from box 0, also 0 from box 1 if master.
  No error codes or watchdog. Missing clocks can stall either direction.
- setup(..., broken=True) should corrupt transmitted sample contents.
