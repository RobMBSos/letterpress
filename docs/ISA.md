# Letterpress: programmer's specification

Draft 1, 2026-12-16. This text is the reference. An independent model is written from it, so anything unclear here is a fault of this text.

## 1. Overview

The chip has four threads and four voices. Thread n runs a program and gives commands to voice n. A voice owns exact timing on up to two output wires and two input wires. Everything runs on one clock, normally 60 MHz.

A **letter** is a drawing of two wires, A and B, over 1 to 16 **ticks**. A voice holds eight letters. It can say letters on its output wires and hear letters on its input wires. A 16 state **table** turns data bits into letters and letters into data bits.

## 2. Threads

- Each thread runs one instruction every 4 clocks in a fixed slot. An instruction that must wait repeats in its slot until it can finish. Waiting has no other effect.
- Registers: r0 to r3, 16 bits, private to the thread. Not cleared by anything.
- Flags of the thread: zero, negative, bad. One return address. One timer.
- Program memory: 512 words of 16 bits. Data memory: 1024 words of 16 bits. Both are shared by all threads and the host. Data addresses use the low 10 bits, program addresses the low 9 bits.
- Four **signals**, numbered 0 to 3, are shared by all threads.
- Time is a 20 bit clock counter. Programs see bits 19 to 4: one unit is 16 clocks, and the value wraps at 65536.
- When the host clears the run bit of a thread, the thread goes back to its start address, its flags and timer watch are cleared, its halted bit is cleared, and its voice is aborted. Registers, voice configuration, the state of the PIN instruction and the mailboxes stay.

## 3. Instructions

rd is [11:10] and rs is [9:8]. Branch offsets are signed and count from the address of the branch itself.

| [15:12] | Name | Fields and meaning |
|---|---|---|
| 0 | SAY | [11:10] count minus 1 (1 to 3 letters), [9] echo, [8:6] first letter, [5:3] second, [2:0] third |
| 1 | SPELL | [11:7] bits minus 1, [6] echo, [5] update the CRC, [4] send the CRC register instead of data |
| 2 | READ | [11:7] bits minus 1, [6] raw, [5] update the CRC. With [6]=1 and [4]=1 it is SYNC: [11:9] letter p, [2:0] letter q |
| 3 | HUNT | [11:4] mask of letters, [3:0] largest distance |
| 4 | BR | [11:8] condition, [7:0] offset |
| 5 | BL | [11] invert, [10:8] letter, [7:0] offset. Branches if the last popped or inspected result ended on that letter |
| 6 | LDI | [9:8]=0: rd = [7:0]. [9:8]=1: the high byte of rd = [7:0]. [9]=1: rd = rd + signed [7:0] |
| 7 | ALU | [7:4] operation, see below |
| 8 | LD | rd = data[rs + [5:0]]. [7]: rs = rs + 1. If rd is rs, the loaded word stays |
| 9 | ST | data[rs + [5:0]] = rd. [7]: then rs = rs + 1 |
| 10 | MOVE | [9:6] selects, see below |
| 11 | WAIT | [11:10] selects, see below |
| 12 | DBNZ | rd = rd - 1, branch by [7:0] unless rd was 1 |
| 13 | CFG | voice word k = rd. [3]=0: k = [9:4]. [3]=1: k = low 6 bits of rs |
| 14 | FLOW | [11:10]=0 jump to [8:0]. 1 call [8:0], which stores the next address. 2 return. 3 timer, see below |
| 15 | CTL | [11:8] selects, see below |

**BR conditions.** 0 always, 1 zero, 2 not zero, 3 bad, 4 not bad, 5 CRC right, 6 CRC wrong, 7 a word from the host waits, 8 the box to the host is free, 9 negative, 10 break flag, 11 voice busy, 12 to 15 signal 0 to 3 is set.

**ALU.** 0 rd = rs. 1 rd + rs. 2 rd - rs. 3 and. 4 or. 5 exclusive or. 6 rd shifted left by [3:0]. 7 rd shifted right by [3:0], zeros come in. 8 rd + signed [3:0]. 9 compare: rd - rs, only the flags change. 10 rd = rs with its bytes swapped. 11 rd = not rs. Every ALU operation sets zero (result is 0) and negative (bit 15 of the result).

**LDI flags.** The add form sets zero from its result. The two load forms clear zero. LDI never changes negative.

**MOVE.** 0 getl, 1 geth: wait for a result of the voice, rd = low or high half of it. They copy its bad flag, its last letter and its bit count to the thread. [5] pops the result. 2 putl, 3 puth: wait until the command queue is free, then write the low or high half of the send buffer from rd. 4 in: wait for a word from the host and take it. 5 out: wait until the box to the host is free and fill it. 6 stat: [15] bad, [14] a result waits and is bad, [13] a result waits, [12] voice busy, [11:6] bit count, [2:0] last letter. 7 pins: the 14 pin inputs. 8 time. 9 wear. 10 and 11: low and high half of the CRC register.

**WAIT.** [11:10]=0 pin: until pin [3:0] equals [8]. 1 timer: until the timer has passed. 2 signal: until signal [1:0] is set, then clear it. 3 with [8]=0: until the voice is idle. 3 with [8]=1: until the break flag is set, then clear it. For pin and break, [9]=1 also ends the wait when the timer has passed.

**Timer.** [9]=0: mark = now + r, [9]=1: mark = mark + r, with r = register [1:0]. The timer has passed when (now - mark) mod 65536 is below 32768. [8] arms the **watch**: from the moment the timer has passed, the voice is held in abort until the next timer instruction. While it is held, commands are accepted and dropped, and getl and geth do not wait: they report bad and letter 7. A timer instruction without [8] disarms the watch.

**CTL.** 0 halt: the thread stops until its run bit is cleared. 1 CRC start: if [5] is set the register becomes 0, otherwise the top [4:0]+1 bits become ones and the rest zeros. 2 table state: both the sending and the hearing state become [3:0]. 3 abort the voice. 4 set signal [1:0]. 5 pin: pin [3:0] gets level [4] and is driven if [5], released otherwise.

Voice commands wait in a queue of one. SAY, SPELL, READ and HUNT wait only for that queue, not for the end of the command.

## 4. Voice configuration

59 words of 16 bits. Change them while the voice is idle, and words 49 and 53 at least 18 clocks after its last letter.

| Word | Content |
|---|---|
| 0 to 31 | Eight letters, four words each: wire A low, wire A high, wire B low, wire B high. Two bits per tick, the last tick of the letter at bits [1:0], the first tick of a letter of L ticks at bits [2L-1:2L-2] |
| 32 to 47 | Table, one word for each state: [2:0] letter for bit 0, [6:3] next state, [9:7] letter for bit 1, [13:10] next state, [14] take |
| 48 | Rate: ticks per clock in units of 1/65536. 0 is one tick on every clock |
| 49 | [3:0] ticks per letter minus 1, [7:4] largest distance of a legal letter, [8] track, [9] wire A open drain, [10] wire B open drain, [12:11] tick source (0 rate, 1 rising, 2 falling, 3 both edges of the tick pin), [13] most significant bit first, [14] send the CRC inverted |
| 50 | Pins: [3:0] say A, [7:4] say B, [11:8] hear A, [15:12] hear B. 14 and 15 are no pin: they say nothing and hear a constant 1 |
| 51, 52 | CRC polynomial, low and high half |
| 53 | [3:0] tick pin, [7:4] lag in clocks, [13:10] break pin, [14] break enabled, [15] break mode |
| 54, 55 | CRC residue, low and high half |
| 56, 57 | Compare mask for wire A and wire B, one bit per tick, the last tick at bit 0 |
| 58 | [7:0] letters that may be heard, [11:8] calm, see below |

Tick codes: 00 low, 01 high, 10 released (x), 11 released and waiting (w).

## 5. Saying

- A said tick lasts until the next tick event of the tick source. Letters follow each other without a gap, also across two commands, if the second command is queued in time and neither of them listens.
- Low drives 0. High drives 1, or releases the wire if it is open drain. x and w release the wire.
- With ticks from a wire, the first letter after a command that listened, or of a command that listens, is on the wires 8 clocks after the edge that ended the one before. Leave 12 clocks to the next edge there if the letter is an echo, so that it can be heard back.
- w also stops time: the tick does not end until the input of the same wire reads high. Time starts again from zero at that moment. Letters with w need at least two clocks per tick.
- A letter lasts at least two clocks, so a letter of one tick needs a tick of two clocks or more.
- When a command ends and no other follows, the wires keep the level of the last tick.
- Clocks between a thread and its voice. The first letter of a command that speaks, given to an idle voice, is on the wire 4 clocks after the pin of a PIN instruction in the same slot would move. After the last letter it said, a voice stays busy for the lag of word 53 and up to 4 clocks more. A thread sees a result 2 clocks after the letter that ended it was judged.
- After reset and after an abort both wires are released.
- SPELL: for each letter, the table row of the sending state gives letter and next state for the next data bit. If take is 0, the row is used as for the current bit but the bit is not used up, and the CRC does not move. Letters of rows without take that follow the last bit still belong to the command: USB needs its stuffed zero also at the end of a packet. A table must not go round for ever without take. With [4] the data bits come from the CRC register, bit 31 first, inverted if word 49 [14] is set, and the register moves with zeros.
- Data order: bit 0 of the send buffer first, or bit 31 first if word 49 [13] is set. The buffer is copied when the command leaves the queue.

## 6. Hearing

- On every tick the inputs of both wires enter a window of the last 16 ticks. The distance of a letter is the number of ticks, of both wires, that the mask includes, that are drawn low or high, and that differ from the window. Letters outside word 58 have distance 63.
- The nearest letter is the one with the smallest distance. The lowest number wins a tie.
- **HUNT** ends at the first tick where a letter in its mask is nearest with a distance of at most d. With track on, it also needs to be no worse than one tick later, and the tick before counts as the phase. So with track on the letter may already have ended on the last tick before the command. Nothing is reported. It sets wear to 0 and copies the sending state to the hearing state.
- **READ** judges one letter for every letter length after the lock. It needs a lock: after a start, a break, an abort or a bad letter a HUNT comes first. Without one the first letter is judged on the next tick. With track on, it takes the best of the ticks one early, on time and one late, and the next letter is due from there. On time wins a tie, then early.
- **Calm** (word 58 [11:8], only with track on) is for wires whose edges shake. 0 is the rule above. With calm k the phase moves by one tick only after enough votes. Every judged letter gives a vote: early or late if that tick is the best of the three, none if it is the one on time. A vote for late adds one to a count, a vote for early subtracts one, and no vote moves the count one step towards zero. When the count reaches k or -k the phase moves by one tick that way and the count is zero again. HUNT also sets it to zero. The letter itself is the one on time, but raw READ and SYNC still take the best of the three, because a first lock may be one tick wrong.
- A heard letter lasts at least two clocks, as a said one does. With letters of one tick and a tick on every clock, the tick between two commands is not judged.
- With track on and a compare mask, keep at least three compared ticks in every stretch between two possible edges. With two, the window one tick early can equal the wire one stretch earlier, and the tie goes to the early side.
- A judged letter is legal if its distance is at most word 49 [7:4] and, unless raw, the table row of the hearing state contains it (as bit 1 only if take is 1). A letter that matches both columns counts as bit 0.
- A legal letter moves the hearing state. If take is 1 it also gives one data bit. An illegal letter ends the command as bad and drops the queued command.
- READ ends after n data bits, raw READ after n letters, SYNC when letter q is heard directly after letter p. The letter that HUNT found, or the last one of the command before, counts as p.
- Received bits enter a 32 bit register from the top, or from the bottom if most significant bit first. The register is not cleared between commands.
- **Echo** (SAY or SPELL): every said letter is judged at its end, `lag` clocks later to allow for the pins and their synchroniser. 3 is the delay inside the chip: the inputs are then read on the last clock of each tick, so the wires may be late by up to one clock less than a tick. A larger value suits slower wires. `lag` only applies to ticks from the rate. SAY echo is raw. After a bad echo the letter that is already on the wires is said to its end, and nobody judges it. An abort or a break forgets the letters that wait for their judgement, but the end of a letter from before may still be on its way for `lag` clocks. So with ticks from the rate, give the next echoing command `lag` clocks after an abort or a break. After an ABORT instruction that is always so up to a lag of 3. An echoing command starts only after the one before it has ended, and the next starts only after its last letter was judged.
- READ, SYNC and echo leave one result: register, bad, last letter, bit count. A new result replaces one that was not popped.
- Wear is the largest distance judged since the last HUNT.

## 7. CRC and break

- One step: the register shifts left by one. If the bit shifted out differs from the data bit, the polynomial is added by exclusive or. A 16 bit CRC uses the top half, with the polynomial in the top half of words 51 and 52.
- CRC right means that the register equals the residue.
- Break, if enabled, mode 0: a rising edge of the break pin. Mode 1: any edge of the break pin while the tick pin is high, in this clock and in the one before. Choosing the pins in word 53 is not an edge. Break sets the break flag and aborts the voice. If the active command was listening, it leaves a bad result with letter 7.

## 8. Pins

P0 to P7 are bidirectional (uio). P8 to P12 are separate inputs (ui 3 to 7) and outputs (uo 2 to 6). P13 is an output (uo 7). The input of P13 reads 1. Inputs pass two flip-flops. A pin named by a voice belongs to it. If several name it, the highest voice wins, and wire B before wire A. Other pins belong to the PIN instruction. A released output of P8 to P13 reads high.

## 9. Host port

SPI mode 0, most significant bit first, words of 16 bits, up to 10 MHz with a 60 MHz clock. ui 0 clock, ui 1 data in, ui 2 select (active low), uo 0 data out, uo 1 interrupt.

A transfer is a header and then any number of words. Header: [15:14] space, [13] read, [11:0] address. The address counts up after every word, except for mailboxes. A read returns one word without meaning first.

| Space | Content |
|---|---|
| 0 | Program memory. Needs at least one thread that is stopped or halted |
| 1 | Data memory. Uses clocks in which no thread loads or stores |
| 2 | Mailboxes, address = thread. Writing fills the box to the thread, reading empties the box from it |
| 3 | Control |

Control: 0 run bits [3:0] and reset of threads and voices [4]. 1 (read only) halted [15:12], word for the host [11:8], box to the thread still full [7:4], voice busy [3:0]. 2 interrupt mask, halted [7:4] and word for the host [3:0]. 3 errors, cleared by writing ones: [0] a memory access was lost, [1] a word was written to a full mailbox and lost. 4 to 7 start address of each thread. 8 to 11 (read only) last letter heard [10:8] and wear [5:0] of each voice. 12 (read only) 4c50 hex.
