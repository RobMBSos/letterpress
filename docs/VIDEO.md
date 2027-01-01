# The video: 90 seconds

One idea, the same as in [the article](ARTICLE.md): **the shape of a signal is data.**

The owner can speak the text, or show it as captions. Every sentence is short enough for one line. The small text on the screen stays in both versions, because it says what the viewer sees.

**RTL simulation** stands in a corner from the first picture on, in shots 1 to 5, 7 and 8. Over the layout in shot 6 it says **Layout. Not made yet**. The board version of shot 7 has its own text.

| Seconds | On the screen | The voice, or the caption |
|---|---|---|
| 0 to 14 | **Shot 1.** The page. Somebody draws: one tick in the 0, two ticks in the start, then the second wire. Small text: *The Verilog of the chip, running in a browser* | This is Letterpress, a chip for wire protocols. None is built in. You draw a zero, a one and a start. The chip speaks them, and hears them. |
| 14 to 24 | **Shot 2.** The slider goes to 5 of 100. Five red boxes appear. Small text: *Red: the chip refused this byte* | It sends itself a text. Now I damage the wire. Five of a hundred ticks are wrong, and the chip refuses five bytes. |
| 24 to 35 | **Shot 3.** Click on the button. The letters change, and the red boxes go away. Hold. Small text: *One throw of the dice. In 200 throws 70 % of the bytes arrived before, 99 % now, and one wrong byte was accepted* | The page moves my letters further apart. Same damage, and every byte arrives. New letters, new limits, the same chip. |
| 35 to 47 | **Shot 4.** [One picture](learning.svg) in three steps: row 1, row 2, then rows 3 and 4 together | It can also learn a wire that nobody described. The chip records. A computer finds the letters. The chip speaks them, and the far end accepts. |
| 47 to 60 | **Shot 5.** Large: *255 of 256*. Then [one wave with two rows of labels](either.svg), the upper row first. Small text: *Invented codes of one known family, no noise* | We tried two hundred and fifty-six random wires. Together, they learned all but one. There, zero and one can change places, and every frame still fits. |
| 60 to 72 | **Shot 6.** The picture of the layout, slowly larger. Five names appear over it, then 18 more. Small text: *Most of the 18 speak a part of their standard* | This is the layout. We made it for five protocols. Then we froze the Verilog, and wrote programs for eighteen more. |
| 72 to 83 | **Shot 7.** The two models agree, or the board. See below | See below. |
| 83 to 90 | **Shot 8.** The page again, and somebody draws. Small text: *robmbsos.github.io/letterpress/play.html* | Now draw your own letters. |

## Shot 7, with and without the board

Choose one. The board version may only be used if the demo has passed on a real board.

| | On the screen | The voice, or the caption |
|---|---|---|
| **Without the board** | A terminal with `tools/five.sh 4` and its last line, "Chip and model agree on every wire, every letter and every byte." | A second model agrees with the chip on every byte. But all of this is simulation. The chip is not made yet. |
| **With the board** | The board with its one wire, then the terminal with PASS. Small text: *An FPGA board with the same design. Not the chip* | This is the design on a test board. The chip itself is not made yet. |

## How to record each shot

Record the screen at 1920 by 1080 and 30 pictures a second. Use the light theme of the system. Record without sound, and speak later over the finished pictures.

**Get ready, once.** You need this repository, Python 3 and Node. Open a terminal in the top folder of the repository, with large letters: 20 points, about 100 columns. Run the command of shot 7 once before you record.

**Shots 1, 2 and 3 are one recording.** About one minute of work.

1. Open `docs/play.html` in Chrome, in full screen. The network is not needed.
2. Set the zoom of the browser to 67 %. Scroll until "1. Draw the letters" is at the top. The letters, the sliders and the row of bytes are now on the screen together.
3. Do not press a preset. Click on tick 1 of **Letter 0**, and on ticks 3 and 4 of **Start**. Each one goes up. Then press **Use the second wire**. It adds the mirror of the first. This is shot 1.
4. Drag the slider **Wrong ticks** until it says **5 of 100**. The arrow keys move it by 0.5. Under the bytes you must read "13 of 18 bytes arrived". This is shot 2.
5. Press **Look for a stronger alphabet**. The answer comes at once. Under the bytes you must read "All 18 bytes arrived". Wait 5 seconds. This is shot 3.

The page always makes the same damage after it is opened, so these numbers come every time. Do not press "Another throw of the dice" before. If something is different, load the page again. `node web/dice.mjs 1` checks the same two numbers in a second, without a browser, and `node web/dice.mjs` gives the ones for 200 throws.

The page uses only the middle third of the screen, so its text is small. Cut it larger in the edit: for shot 1 the letters, for shot 2 the slider and the bytes, for shot 3 first the new letters and then the bytes.

**Shot 4.** Open `docs/learning.svg` in Chrome and make it as large as the screen allows. Take one picture of the screen. In the edit, show row 1, then row 2, then rows 3 and 4 together, about 4 seconds each.

The picture is made from a real run, the second wire of the seed "Jane Street". The wire in row 1 is what the chip recorded, and the wire in row 3 was read from its pin. To see the same letters in a terminal, with Docker:

```sh
FROM=1 TO=2 tools/unknown.sh "Jane Street" 2
```

**Shot 5.** Write "255 of 256" in the edit and show it for 5 seconds. Then open `docs/either.svg` in Chrome, as large as the screen allows, and take one picture of the screen. Show the upper row of labels and the wave first, and the lower row 3 seconds later. The code is that of wire 245 of [the round](UNKNOWN.md#the-result), the one without an answer. The data are made up.

**Shot 6.** Open `docs/area.png` in any picture viewer. Let the edit make it slowly larger, for 12 seconds. Write the names over it:

- After 3 seconds: UART, SPI, I2C, USB low speed, 10BASE-T.
- After 7 seconds: CAN, SWD, JTAG, PS/2, 1-Wire, WS2812, S/PDIF, HDMI-CEC, MDIO, LIN, NEC infrared, DShot600, MIL-STD-1553B, ARINC 429, DMX512, DALI, Modbus RTU, USB Power Delivery.

**Shot 7, without the board.** The command needs Node and Python, no Docker, and about 20 seconds. Cut the wait and hold the last line for 7 seconds.

```sh
tools/five.sh 4
```

**Shot 7, with the board.** Nobody has tried this shot. The FPGA version is not in this repository yet, and the design has not run on a board. The command below comes from its draft, so check it and the wire with `fpga/README.md` when that folder is here. Film the board so that both ends of the one jumper wire can be seen, and then the terminal with the word PASS. If the demo does not pass, use the version without the board.

```sh
python3 fpga/demo.py drawn --seed "Jane Street"
```

**Shot 8.** Open the page again, zoom 100 %. Click on a few ticks of Letter 0, so that the drawing changes while the text is on the screen. Record 7 seconds.

## Before you publish

- Do not cut away the small text or the words in the corner.
- Read the voice aloud with a clock. If it is too long, leave out the first sentence of shot 2 first.
- If a number on the screen is not the number in the voice, record again. Do not change the picture.
