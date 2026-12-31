# The video: 90 seconds

One idea, the same as in [the article](ARTICLE.md): **the shape of a signal is data.**

The owner can speak the text, or show it as captions. Every sentence is short enough for one line. The small text on the screen stays in both versions, because it says what the viewer sees.

| Seconds | On the screen | The voice, or the caption |
|---|---|---|
| 0 to 11 | **Shot 1.** The page, letters of Manchester code. The mouse shows the 0, the 1 and the start. Small text: *The Verilog of the chip, running in a browser* | This chip has no protocol inside. You draw a zero, a one and a start. It says them, and it hears them. |
| 11 to 23 | **Shot 2.** The slider goes to 5 of 100. Four red boxes appear | Here it sends a text to itself. Now I damage the wire. Five of a hundred ticks are wrong, and four bytes are lost. |
| 23 to 39 | **Shot 3.** Click on the button. The letters change, and the red boxes go away. Hold for 5 seconds | I ask for letters that differ more. The damage stays at five of a hundred, but every byte arrives. The gates did not change. Only the drawings did. |
| 39 to 54 | **Shot 4.** A terminal. The command, a cut, then the lines with "learned and right" | It can also learn a wire that nobody described. The chip records. A computer finds the letters. Then the chip speaks them, and the far end understands. |
| 54 to 65 | **Shot 5.** The table under "The result" in [UNKNOWN.md](UNKNOWN.md#the-result). Small text: *Invented codes of one known family. Simulation, no noise* | We tried it with two hundred and fifty-six random wires. It learned all but one. That one, nobody can know. |
| 65 to 76 | **Shot 6.** The picture of the layout, slowly larger. Small text: *Most of the 18 speak a part of their standard* | This is the layout. We made it for five protocols. Then it learned eighteen more, and not one gate changed. |
| 76 to 84 | **Shot 7.** The board, or the replacement. See below | See below. |
| 84 to 90 | **Shot 8.** The page again. Small text: *robmbsos.github.io/letterpress/play.html* | Now draw your own letters. |

## Shot 7, with and without the board

Choose one. The board version may only be used if the demo has passed on a real board.

| | On the screen | The voice, or the caption |
|---|---|---|
| **Without the board** | A terminal with `tools/five.sh 4` and its last line. Small text: *The chip and a second model, on the same pins* | So far, all of this is simulation. The chip is not made yet, and no real device has heard it. |
| **With the board** | The board with its one wire, then the terminal with PASS. Small text: *An FPGA board with the same design. Not the chip* | This is the design on a test board. The chip itself is not made yet. |

## How to record each shot

Record the screen at 1920 by 1080 and 30 pictures a second. Use the light theme of the system. Record without sound, and speak later over the finished pictures.

**Get ready, once.** You need this repository, Docker, Python 3 and Node. Open a terminal in the top folder of the repository, with large letters: 20 points, about 100 columns. Run the commands of shots 4 and 7 once before you record. The first run loads an image of more than 10 gigabytes and builds the simulator, so it can take long.

**Shots 1, 2 and 3 are one recording.** About one minute of work.

1. Open `docs/play.html` in Chrome, in full screen. The network is not needed.
2. Set the zoom of the browser to 67 %. Scroll until "1. Draw the letters" is at the top. The letters, the sliders and the row of bytes are now on the screen together.
3. Press **Manchester, as 10BASE-T**. Move the mouse over Letter 0, Letter 1 and Start. This is shot 1.
4. Drag the slider **Wrong ticks** until it says **5 of 100**. The arrow keys move it by 0.5. Under the bytes you must read "14 of 18 bytes arrived". This is shot 2.
5. Press **Look for a stronger alphabet**. The answer comes at once. Under the bytes you must read "All 18 bytes arrived". Wait 5 seconds. This is shot 3.

The page always makes the same damage after it is opened, so these numbers come every time. Do not press "Another throw of the dice" before. If something is different, load the page again.

The page uses only the middle third of the screen, so its text is small. Cut it larger in the edit: for shot 1 the letters, for shot 2 the slider and the bytes, for shot 3 first the new letters and then the bytes.

**Shot 4.** The command needs about 30 seconds. Cut the wait.

```sh
FROM=1 TO=2 tools/unknown.sh "Jane Street" 2
```

Show the command, then the first two lines of the answer. They say "learned and right", the drawing that was found, and "the far end took 3 of 3 frames of the chip". Make these lines larger in the edit.

**Shot 5.** Open [docs/UNKNOWN.md](UNKNOWN.md#the-result) on GitHub and scroll to "The result". Show the table with 255, 1, 0, 0. Ten seconds.

**Shot 6.** Open `docs/area.png` in any picture viewer. Let the edit make it slowly larger. Ten seconds.

**Shot 7, without the board.** The command needs Node and Python, no Docker, and about 20 seconds. Cut the wait. The last line is "Chip and model agree on every wire, every letter and every byte."

```sh
tools/five.sh 4
```

**Shot 7, with the board.** Nobody has tried this shot. The FPGA version is not in this repository yet, and the design has not run on a board. The command below comes from its draft, so check it and the wire with `fpga/README.md` when that folder is here. Film the board so that both ends of the one jumper wire can be seen, and then the terminal with the word PASS. If the demo does not pass, use the version without the board.

```sh
python3 fpga/demo.py drawn --seed "Jane Street"
```

**Shot 8.** Open the page again, zoom 100 %. Click on a few ticks of Letter 0, so that the drawing changes while the text is on the screen. Ten seconds.

## Before you publish

- Shots 1 to 6 are simulation. Do not cut the small text away.
- Read the voice aloud with a clock. If it is too long, leave out the second sentence of shot 4 first.
- If a number on the screen is not the number in the voice, record again. Do not change the picture.
