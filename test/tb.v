// Copyright (c) 2026 The Letterpress authors
// SPDX-License-Identifier: Apache-2.0
`default_nettype none
`timescale 1ns / 1ps

// Two chips with separate clocks on one board. P0..P7 are shared wires with pulls that
// the test sets. The outputs P8..P12 of one chip reach the inputs of the other when
// `link` is high, otherwise the test drives the inputs.
module tb;
`ifdef DUMP
  initial begin
    $dumpfile("tb.fst");
    $dumpvars(0, tb);
  end
`endif

  reg clk = 0, peer_clk = 0, rst_n = 0, peer_rst_n = 0, ena = 1, link = 0;
  reg  [2:0] spi = 3'b100, peer_spi = 3'b100;       // select, data, clock
  reg  [4:0] in = 5'h1f, peer_in = 5'h1f;
  reg  [7:0] ext_o = 0, ext_oe = 0;                 // what the test drives on P0..P7
  reg  [7:0] pull = 8'hfe;                          // D+ has a pull-down, the rest pull-ups
  wire [7:0] uo_out, uio_out, uio_oe, peer_uo, peer_uio_out, peer_uio_oe;
  wire [7:0] bus;
  // Wired logic without tristate nets, so that every simulator can run it. A wire that two
  // sides drive to different levels reads low and raises `clash`.
  wire [7:0] high = (uio_oe & uio_out) | (peer_uio_oe & peer_uio_out) | (ext_oe & ext_o);
  wire [7:0] low = (uio_oe & ~uio_out) | (peer_uio_oe & ~peer_uio_out) | (ext_oe & ~ext_o);
  assign bus = ~low & (high | pull);
  reg clash = 0;
  // A reset clears it, so that one failed test does not fail every test after it.
  always @(posedge clk) if (!rst_n) clash <= 0; else if (peer_rst_n && |(high & low)) clash <= 1;
  wire [4:0] to_peer = uo_out[6:2];
  wire [4:0] to_chip = peer_uo[6:2];

  tt_um_letterpress user_project (
      .ui_in({link ? to_chip : in, spi}), .uo_out(uo_out),
      .uio_in(bus), .uio_out(uio_out), .uio_oe(uio_oe), .ena(ena), .clk(clk), .rst_n(rst_n)
  );
  tt_um_letterpress peer (
      .ui_in({link ? to_peer : peer_in, peer_spi}), .uo_out(peer_uo),
      .uio_in(bus), .uio_out(peer_uio_out), .uio_oe(peer_uio_oe), .ena(ena), .clk(peer_clk), .rst_n(peer_rst_n)
  );

  // For judges that are not ours (outside.py). While `tape` is not zero, every clock of the first
  // chip writes three bytes to tapes/<tape>.bin: the shared wires, its outputs and its inputs.
  reg [15:0] tape = 0;
  integer tape_file = 0;
  always @(tape) begin
    if (tape_file != 0) $fclose(tape_file);
    tape_file = 0;
    if (tape != 0) tape_file = $fopen($sformatf("tapes/%0d.bin", tape), "wb");
  end
  always @(posedge clk)
    if (tape_file != 0) $fwrite(tape_file, "%c%c%c", bus, uo_out, {link ? to_chip : in, spi});

`ifdef GL_TEST
  // Memory wakes up with arbitrary words, as it does on silicon, not with the unknown of the
  // simulator. A new `wake` fills both chips again, so no test can lean on an old word.
  // On the RTL, Verilator starts memory and registers at random by itself (see the Makefile).
  `define DATA_WORDS(chip) chip.\data_memory.sram .i_SRAM_1P_behavioral_bm_bist.memory
  `define PROGRAM_WORDS(chip) chip.\program_memory.sram .i_SRAM_1P_behavioral_bm_bist.memory
  reg [31:0] wake = 0;
  reg [31:0] noise;
  integer word;
  always @(wake) begin
    noise = wake;
    for (word = 0; word < 1024; word = word + 1) begin
      noise = noise * 32'd1664525 + 32'd1013904223;
      `DATA_WORDS(user_project)[word] = noise[31:16];
      `DATA_WORDS(peer)[word] = ~noise[30:15];
      if (word < 512) begin
        `PROGRAM_WORDS(user_project)[word] = noise[29:14];
        `PROGRAM_WORDS(peer)[word] = ~noise[28:13];
      end
    end
  end
`endif
endmodule
