# AUD branch trace

[Renesas SH7058 Hardware Manual Rev. 3.0](https://www.renesas.com/en/document/mah/sh-2e-sh7058-f-ztat-tm-hardware-manual),
sections 5.1, 20.1-20.3, pp. 729-734 and 27, figs. 27.2 and 27.26,
pp. 996-997. Trace source drives AUDCK, /AUDSYNC, AUDATA[3:0] to a probe.
Begin after external reset with AUDMD low. The separate RAM monitor mode
is outside the drawn decoder. Level translation and probe are external.

AUDCK is Pφ, 10 to 20 MHz (50 to 100 ns), 40 to 60 percent high.
Data and sync change 0 to 40 ns after the rising edge, held until at
least the next rise. A probe takes the previous value at each rise.
With sync high send idle 3 or command 8/9/A/B for 1/2/4/8 nibbles.
With sync low send the low nibbles of the destination, least first.
Use the shortest width matching the unchanged upper bits of the last
completed address (initially zero). A new command can interrupt a transfer.
Discard the incomplete address. Resume idle after the last address.

sigrok 0.5.3 aud samples rising edges and emits the complete destination
on the following high sync. It skips interruptions, undefined commands and
incomplete addresses. It does not check shortest width or timing.

## Works means

- Emit random branch destinations at a legal clock, all four widths,
  idle and interrupted updates, including reuse of the last complete base.
- The probe model sees legal timing and codes. It and sigrok recover
  precisely the completed destinations. There is no reply or CPU to model.

## Works in part means

- A slower clock, fewer widths or no interruptions, with exact destination
  recovery and all other trace rules observed. Name the restriction.
