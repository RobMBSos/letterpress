# Scope: `tdm_audio`, several channels of sound on one wire

There is no standard. Sources: TI PCM3168A (SBAS452A, a codec that sends, receives, is master or slave) and ADI ADAU7118 (rev. A, a transmitter). Where they differ, both are named.

- **Roles.** Somebody makes the clock and the frame (master), the other follows (slave). Independent of that, one side sends and the other receives.
- **Wires.** `BCK` and `LRCK` (frame) from the master. `DATA` from the sender.
- **Frame** (PCM figure 52, ADAU p. 13). It begins with the rising edge of `LRCK`, which comes at a falling edge of `BCK`. `LRCK` is high for one `BCK` at least and low for one at least. Then slots without a gap, high bit first, two's complement.
- **Slots.** PCM: 8 or 4 slots of 32 `BCK`, with 24 bits of data and 8 bits after them that do not count. ADAU table 12: slots of 16, 24 or 32 `BCK`, up to 16 of them, frames of 64 to 512 `BCK`.
- **Two formats.** *Delayed*: the first bit comes one `BCK` after the edge of `LRCK` ("I2S mode"). *Left-justified*: it comes at that edge.
- **Speed.** Any rate of samples from 4 to 192 kHz, `BCK` from 0.256 to 24.576 MHz (ADAU p. 3, 5). No source asks for certain rates. 48 kHz is usual: 12.288 MHz with 8 slots of 32.
- **Times.** Data and `LRCK` change after the falling edge and are taken at the rising edge.
  - `LRCK` and data must stand still from 10 ns before to 10 ns after the rising edge (PCM 8.10, ADAU table 2). This is what the other side needs, so the chip is judged by it, as master and as slave.
  - `BCK` is high and low for at least 18 ns each (ADAU). PCM asks for 15 ns to receive and 35 ns to send.
  - The model as sender changes its data 0 to 30 ns after the falling edge (PCM 8.10). The chip as receiver has to live with that.
- **What the decoder reads.** `Channel n: value` for each slot, n from 1 on, for a slot width that it is told (`bps`). It takes data at the edge that it is told, here the rising one. It reads **the delayed format only**. The left-justified one it reads one bit late: it has no option for that format. We call this a limit, not a fault, because it never says that it knows it. It prints a slot only when its last bit has come, and the 8 bits that do not count are in the value.
- **Outside of the chip.** The converters, the system clock of a codec (256 or 512 times the rate), line drivers.

## Works means

1. Sender as master: 8 slots of 32 with 24 bits of data, 16 slots of 16, and one more of the ADAU table. Random samples, at least 20 frames without a break. The decoder reads every slot of every frame, and the model finds every time inside the table.
2. Sender as slave: the same against the clock of the model, with `LRCK` high for one `BCK`, for half of the frame and for all but one `BCK`.
3. Receiver as master and as slave: the host gets every sample of the model, in the right slot, none twice and none lost. As slave it finds the frame also when it starts in the middle of one.
4. Both formats. The left-justified one is judged by the model alone.
5. The rate is one from 4 to 192 kHz with a `BCK` from 0.256 to 24.576 MHz. It is stated for each case, with the highest `BCK` that the chip reached as slave. As slave the clock of the model may have any phase to that of the chip.

## Works in part means

At least one of the four cases (sender or receiver, master or slave) holds completely in the delayed format, for one kind of frame. What is missing is named: a case, the left-justified format, a width, a number of slots.
