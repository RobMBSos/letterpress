// Copyright (c) 2026 The Letterpress authors
// SPDX-License-Identifier: Apache-2.0
`default_nettype none

// The voice in this proof may answer anything. Its outputs come from outside.
module voice_free (
    input  wire [96:0] free,
    input  wire        clk, rst, cfg_we, cmd_v, tx_we, tx_hi, crc_start, state_set, abort, res_take, brk_clr,
    input  wire [5:0]  cfg_a,
    input  wire [15:0] cfg_d, pin, cmd,
    output wire [3:0]  say_a, say_b,
    output wire        a_o, a_oe, b_o, b_oe, cmd_r, busy, res_v, res_bad, crc_ok, brk,
    output wire [31:0] res_d, crc,
    output wire [2:0]  res_last,
    output wire [5:0]  res_n, wear
);
  assign {say_a, say_b, a_o, a_oe, b_o, b_oe, cmd_r, busy, res_v, res_bad, crc_ok, brk, res_d, crc, res_last, res_n, wear} = free;
endmodule

// Two chips that differ in everything but one thread: other programs in the other threads,
// other words from the host to them, other answers of their voices, stopped or running.
// If that thread starts equal in both, it stays equal in every clock until the next reset.
module pair (
    input wire clk
);
  localparam W = `WHO, V = 97;
  wire rst = 0;                      // from one reset to the next
  wire [1:0] turn[0:1];
  wire [3:0] shared[0:1];
  wire [`VIEW-1:0] view[0:1];
  wire [15:0] p_data[0:1], d_rdata[0:1];
  wire [3:0] run[0:1], in_v[0:1], out_take[0:1];
  wire [35:0] start[0:1];
  wire [63:0] in_d[0:1];
  wire [4*V-1:0] free[0:1];
  (* anyseq *) wire [13:0] pin_i;
  genvar k;
  generate
    for (k = 0; k < 2; k = k + 1) begin : chip
      (* anyseq *) wire [15:0] any_p, any_d;
      (* anyseq *) wire [3:0] any_run, any_in, any_take;
      (* anyseq *) wire [35:0] any_start;
      (* anyseq *) wire [63:0] any_word;
      (* anyseq *) wire [4*V-1:0] any_free;
      assign p_data[k] = any_p;
      assign d_rdata[k] = any_d;
      assign run[k] = any_run;
      assign in_v[k] = any_in;
      assign out_take[k] = any_take;
      assign start[k] = any_start;
      assign in_d[k] = any_word;
      assign free[k] = any_free;
      core dut (
          .clk(clk), .rst(rst), .p_data(p_data[k]), .d_rdata(d_rdata[k]), .run(run[k]), .start(start[k]),
          .in_v(in_v[k]), .in_d(in_d[k]), .out_take(out_take[k]), .pin_i(pin_i),
          .free(free[k]), .view(view[k]), .shared(shared[k]), .turn(turn[k])
      );
    end
  endgenerate
  always @* begin
    // what the world gives to this thread is the same in both
    assume (run[0][W] == run[1][W]);
    assume (start[0][9*W+:9] == start[1][9*W+:9]);
    assume (in_v[0][W] == in_v[1][W]);
    assume (in_d[0][16*W+:16] == in_d[1][16*W+:16]);
    assume (out_take[0][W] == out_take[1][W]);
    assume (free[0][V*W+:V] == free[1][V*W+:V]);     // its voice gives equal answers to equal questions
    if (turn[0][1]) assume (p_data[0] == p_data[1]);  // the program word of this thread
    if (turn[0][0]) assume (d_rdata[0] == d_rdata[1]);// the data word of this thread
    assume (shared[0] == shared[1]);                  // the flags when it looks at them
    if ($initstate) assume (view[0] == view[1]);
    assert (view[0] == view[1]);
    // the two chips really differ: one works while the other one stands still
    cover (run[0] == 4'hf && run[1] == (4'd1 << W) && view[0] == view[1] && p_data[0] != p_data[1]);
  end
endmodule
