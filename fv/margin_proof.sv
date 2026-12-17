// Copyright (c) 2026 The Letterpress authors
// SPDX-License-Identifier: Apache-2.0
`default_nettype none

// Why the distance between letters matters. tools/alphabet.py prints, for an alphabet, the
// smallest number of compared ticks in which two letters differ. If that number is more than
// twice the damaged ticks, the matcher still reports the letter that was sent.
// The letters, the sent one, the damage and its place are all free.
module margin_proof (
    input wire clk
);
  localparam T = `TICKS, N = 8;
  (* anyconst *) wire [N*T*4-1:0] letters;
  (* anyconst *) wire [2*T-1:0] window, mask;
  (* anyconst *) wire [N-1:0] audible;
  (* anyconst *) wire [2:0] sent, other;
  wire [2:0] nearest;
  wire [5:0] distance;
  hear #(.T(T), .N(N)) dut (.*);

  function automatic [5:0] ones(input [2*T-1:0] v);
    ones = 0;
    for (int i = 0; i < 2 * T; i = i + 1) ones = ones + {5'd0, v[i]};
  endfunction
  wire [4*T-1:0] s = letters[sent*T*4+:T*4], o = letters[other*T*4+:T*4];
  reg  [2*T-1:0] damage, apart;
  always @*
    for (int i = 0; i < 2 * T; i = i + 1) begin
      damage[i] = mask[i] && !s[2*i+1] && s[2*i] != window[i];
      apart[i] = mask[i] && !s[2*i+1] && !o[2*i+1] && s[2*i] != o[2*i];
    end
  reg [1:0] age = 0;
  always @(posedge clk) if (age != 2) age <= age + 1;
  always @* begin
    assume (audible[sent]);
    // "other" stands for whichever letter the matcher prefers, so this covers all of them
    if (age == 2) begin
      assume (other == nearest);
      if (other != sent) assume ({1'b0, ones(apart)} > {ones(damage), 1'b0});
      assert (nearest == sent);
      assert (distance == ones(damage));
    end
  end
endmodule
