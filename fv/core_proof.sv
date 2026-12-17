// Copyright (c) 2026 The Letterpress authors
// SPDX-License-Identifier: Apache-2.0
//
// Placed inside the module core by fv/run.sh, just before its last line. "view" is everything
// that thread `WHO has and does: its registers and flags, its instruction while it is on its
// way, its timer, its boxes, and each command to its voice. A value that passes through a
// shared register counts only in the clocks in which it belongs to this thread.
  localparam W = `WHO;
  reg [1:0] t_was;                   // thread that executed in the last clock
  always @(posedge clk) t_was <= t;
  wire asks = cfg_we[W] || cmd_v[W] || tx_we[W] || crc_start[W] || state_set[W];
  wire mine = t_was == W;
  assign view = {
      slot, pre, t, t_was, clock,
      pc[W], link[W], r[4*W], r[4*W+1], r[4*W+2], r[4*W+3], due[W],
      zero[W], neg[W], bad[W], watch[W], load[W], load_r[W], seen[W], bits[W], expired[W], halted[W],
      pre == W ? fetched : 1'b0,
      t == W ? {valid, ir, a, b, mark, here, back, m} : 99'd0,
      t == W ? {awake, passed, late, full, f_zero, f_neg, f_bad, f_ok, f_in, f_out, f_brk, f_busy, f_res, f_res_bad, f_watch, f_seen, f_last, f_n} : 27'd0,
      mine ? {put, put_r, put ? put_d : 16'd0} : 21'd0,
      mine ? {d_en, d_we, d_en ? d_addr : 10'd0, d_we ? d_wdata : 16'd0} : 28'd0,
      cfg_we[W], cmd_v[W], tx_we[W], crc_start[W], state_set[W], abort[W], res_take[W], brk_clr[W],
      {tx_we[W] && tx_hi, cfg_we[W] ? cfg_a : 6'd0, asks ? word : 16'd0},
      in_take[W], out_v[W], out_d[16*W+:16]
  };
  // The only two things that threads share on purpose: the flags and the data memory.
  assign shared = {t == W ? flag : 4'd0};
  assign turn = {pre == W, slot == W};
  // A voice is asked something only in the clock after its thread ran, so two commands, or an
  // abort and a command, are four clocks apart. fv/voice_proof.sv uses this.
  always @* if (asks || abort[W]) assert (mine);
  always @* if (put) assert (put_r[3:2] == t_was);
  always @* if ($initstate) assume (pre == slot - 2'd1 && t == slot - 2'd2 && !asks && !abort[W] && !put);
  always @* assert (pre == slot - 2'd1 && t == slot - 2'd2);
