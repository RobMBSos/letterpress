// Copyright (c) 2026 The Letterpress authors
// SPDX-License-Identifier: Apache-2.0
`default_nettype none

// What the matcher promises, for every alphabet, every window and every mask:
//   1. the letter it reports is an audible one and no other letter is nearer,
//   2. on a tie it is the one with the lowest number,
//   3. the distance is the number of compared ticks that differ.
module hear_proof (
    input wire clk
);
  localparam T = `TICKS, N = 8;
  (* anyseq *) wire [N*T*4-1:0] letters;
  (* anyseq *) wire [2*T-1:0] window, mask;
  (* anyseq *) wire [N-1:0] audible;
  wire [2:0] nearest;
  wire [5:0] distance;
  hear #(.T(T), .N(N)) dut (.*);

  // The same question asked in the plainest way, two clocks earlier.
  function automatic [5:0] differ(input [4*T-1:0] letter, input [2*T-1:0] w, input [2*T-1:0] m);
    differ = 0;
    for (int i = 0; i < 2 * T; i = i + 1) if (m[i] && !letter[2*i+1] && letter[2*i] != w[i]) differ = differ + 1;
  endfunction
  reg [5:0] want[0:N-1], was[0:N-1];
  reg [1:0] age = 0;
  always @(posedge clk) begin
    if (age != 2) age <= age + 1;
    for (int i = 0; i < N; i = i + 1) begin
      want[i] <= audible[i] ? differ(letters[i*T*4+:T*4], window, mask) : 6'd63;
      was[i] <= want[i];
    end
  end
  always @* if (age == 2) begin
    assert (distance == was[nearest]);
    for (int i = 0; i < N; i = i + 1) begin
      assert (distance <= was[i]);
      if (i < nearest) assert (distance < was[i]);
    end
  end
endmodule
