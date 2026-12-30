# EM4100 read-only tag

[EM Microelectronic EM4100, 2004](https://docs.rs-online.com/6ee7/0900766b8161beae.pdf),
pp. 2, 4-6 and 8, figs. 6-8. One wire from tag to reader at the modulation
boundary. The tag has no commands. Outside are field generation, coils, power
recovery, clock extraction, load switch and demodulator. Use the field clock
as reference. A field of 100 to 150 kHz is legal. No extra jitter is specified.

The drawn decoder reads Manchester parts A5 and A6 (32 and 64 field cycles
per bit). In fig. 6 high means switch off, a one falls at mid-bit, a zero
rises. Set sigrok polarity to active-high for this convention. Inversion at
the demodulator is allowed. Biphase (32/64) and PSK (16) are different mask
options outside this decoder, despite its rate menu.

Nine ones, then ten nibbles (two customer, eight data, most significant
first), each with even row parity, four even column parities in the same
order, then zero. Repeat these 64 bits continuously while powered.
sigrok 0.5.3 em4100 reports the 40-bit tag after parity checks. It labels
the stop without checking its value. It needs edges to establish phase and
finish the last bit. Capture across frame boundaries.

## Works means

- Emulate a Manchester tag at a specified legal field and divider, with
  random customer and data bits. Repeat without gaps or changes.
- The reader model accepts the timing, coding, header, both parities and
  stop. sigrok reports each complete tag exactly. No reply is expected.

## Works in part means

- An isolated complete tag, a slower stream, or only a restricted field of
  the ID works. State the limitation and show the same content checks.
