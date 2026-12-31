# The video: 90 seconds

One idea, the same as in [the article](ARTICLE.md): **the shape of a signal is data.**

The owner can speak the text, or show it as captions. Every sentence is short enough for one line. The small text on the screen stays in both versions, because it says what the viewer sees.

| Seconds | On the screen | The voice, or the caption |
|---|---|---|
| 0 to 13 | **Shot 1.** The page. The mouse draws: four clicks make a new zero. Then it points at the 0, the 1 and the start. Small text: *The Verilog of the chip, running in a browser* | This is Letterpress, a chip for wire protocols. None is built in. You draw a zero, a one and a start. The chip speaks them, and hears them. |
| 13 to 23 | **Shot 2.** The slider goes to 5 of 100. Four red boxes appear | It sends itself a text. Now I damage the wire. Five of a hundred ticks are wrong, and four bytes are lost. |
| 23 to 34 | **Shot 3.** Click on the button. The letters change, and the red boxes go away. Hold | The page moves my letters further apart. The damage stays, but every byte arrives. The chip is the same. Only the drawing changed. |
| 34 to 48 | **Shot 4.** [Four pictures](learning.svg), one after the other: the recorded wire, the letters, the new frame, the three accepted frames | It can also learn a wire that nobody described. The chip records it. A computer finds the letters. The chip speaks new data in them, and the far end accepts it. |
| 48 to 60 | **Shot 5.** The table under "The result" in [UNKNOWN.md](UNKNOWN.md#the-result). Small text: *Invented codes of one known family. Simulation, no noise* | We tried two hundred and fifty-six random wires. Together, chip and computer learned all but one. There, zero and one can change places, and every frame still fits. |
| 60 to 76 | **Shot 6.** The picture of the layout, slowly larger. Small text: *USB at low speed, Ethernet at 10 Mb/s. Most of the 18 speak a part of their standard* | This is the layout. We made it for UART, SPI, I2C, USB and Ethernet. Then it learned eighteen more, like CAN, HDMI-CEC and USB Power Delivery. Not one gate changed. |
| 76 to 86 | **Shot 7.** The two models agree, or the board. See below | See below. |
| 86 to 90 | **Shot 8.** The page again, and somebody draws. Small text: *robmbsos.github.io/letterpress/play.html* | Now draw your own letters. |

## Shot 7, with and without the board

Choose one. The board version may only be used if the demo has passed on a real board.

| | On the screen | The voice, or the caption |
|---|---|---|
| **Without the board** | A terminal with `tools/five.sh 4` and its last line, "Chip and model agree on every wire, every letter and every byte." | A second model agrees with the chip on every byte. But all of this is simulation. The chip is not made yet. |
| **With the board** | The board with its one wire, then the terminal with PASS. Small text: *An FPGA board with the same design. Not the chip* | This is the design on a test board. The chip itself is not made yet. |

## How to record each shot

Record the screen at 1920 by 1080 and 30 pictures a second. Use the light theme of the system. Record without sound, and speak later over the finished pictures.

**Get ready, once.** You need this repository, Python 3 and Node. Open a terminal in the top folder of the repository, with large letters: 20 points, about 100 columns. Run the command of shot 7 once before you record. Docker is only needed for the command of shot 4, which you do not have to show. Its first run loads an image of more than 10 gigabytes and can take long.

**Shots 1, 2 and 3 are one recording.** About one minute of work.

1. Open `docs/play.html` in Chrome, in full screen. The network is not needed.
2. Set the zoom of the browser to 67 %. Scroll until "1. Draw the letters" is at the top. The letters, the sliders and the row of bytes are now on the screen together.
3. Do not press a preset. Under **Letter 0** click on the first four ticks, from left to right. Each one goes up. Letter 0 is now high for four ticks and low for four. Move the mouse over Letter 1 and Start. This is shot 1.
4. Drag the slider **Wrong ticks** until it says **5 of 100**. The arrow keys move it by 0.5. Under the bytes you must read "14 of 18 bytes arrived". This is shot 2.
5. Press **Look for a stronger alphabet**. The answer comes at once. Under the bytes you must read "All 18 bytes arrived". Wait 5 seconds. This is shot 3.

The page always makes the same damage after it is opened, so these numbers come every time. Do not press "Another throw of the dice" before. If something is different, load the page again.

The page uses only the middle third of the screen, so its text is small. Cut it larger in the edit: for shot 1 the letters, for shot 2 the slider and the bytes, for shot 3 first the new letters and then the bytes.

**Shot 4.** Open `docs/learning.svg` in Chrome and make it as large as the screen allows. Take one picture of the screen. In the edit, show its four rows one after the other, each with its sentence: about 3 seconds for each row.

The picture is made from a real run, the second wire of the seed "Jane Street". The wire in row 1 is what the chip recorded, and the wire in row 3 was read from its pin. If you want to see the same letters in a terminal, this takes about 30 seconds:

```sh
FROM=1 TO=2 tools/unknown.sh "Jane Street" 2
```

**Shot 5.** Open [docs/UNKNOWN.md](UNKNOWN.md#the-result) on GitHub and scroll to "The result". Show the table with 255, 1, 0, 0. Record 12 seconds.

**Shot 6.** Open `docs/area.png` in any picture viewer. Let the edit make it slowly larger, for 16 seconds.

**Shot 7, without the board.** The command needs Node and Python, no Docker, and about 20 seconds. Cut the wait and hold the last line for 6 seconds.

```sh
tools/five.sh 4
```

**Shot 7, with the board.** Nobody has tried this shot. The FPGA version is not in this repository yet, and the design has not run on a board. The command below comes from its draft, so check it and the wire with `fpga/README.md` when that folder is here. Film the board so that both ends of the one jumper wire can be seen, and then the terminal with the word PASS. If the demo does not pass, use the version without the board.

```sh
python3 fpga/demo.py drawn --seed "Jane Street"
```

**Shot 8.** Open the page again, zoom 100 %. Click on a few ticks of Letter 0, so that the drawing changes while the text is on the screen. Record 5 seconds.

## Before you publish

- Shots 1 to 6 are simulation. Do not cut the small text away.
- Read the voice aloud with a clock. If it is too long, leave out the first sentence of shot 2 first.
- If a number on the screen is not the number in the voice, record again. Do not change the picture.
