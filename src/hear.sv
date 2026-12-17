// Copyright (c) 2026 The Letterpress authors
// SPDX-License-Identifier: Apache-2.0
`default_nettype none

// Matcher. Compares the last T ticks of both wires with all N letters at once and
// reports the nearest letter and the number of ticks that differ.
//
// A tick of a letter is two bits per wire: 00 low, 01 high, 10 released and not
// compared, 11 released and held until the wire reads high. Bit 1 set means that the
// tick does not take part in the comparison.
//
// Two clocks of delay: distances, then the minimum. The lowest letter wins a tie.
module hear #(
    parameter T = 16,
    parameter N = 8
) (
    input  wire             clk,
    input  wire [N*T*4-1:0] letters,
    input  wire [2*T-1:0]   window,   // bit 0 is the newest tick, wire B in the upper half
    input  wire [2*T-1:0]   mask,     // ticks that are compared
    input  wire [N-1:0]     audible,  // letters that may be heard
    output reg  [2:0]       nearest,
    output reg  [5:0]       distance
);
  function automatic [5:0] ones(input [2*T-1:0] v);
    integer i;
    begin
      ones = 6'd0;
      for (i = 0; i < 2 * T; i = i + 1) ones = ones + {5'd0, v[i]};
    end
  endfunction

  // {distance, letter}: the smaller distance, or the first argument on a tie
  function automatic [8:0] least(input [8:0] a, input [8:0] b);
    least = (b[8:3] < a[8:3]) ? b : a;
  endfunction

  reg [5:0] d[0:N-1];
  genvar g, k;
  generate
    for (g = 0; g < N; g = g + 1) begin : letter
      wire [2*T-1:0] wrong;
      for (k = 0; k < 2 * T; k = k + 1) begin : tick
        assign wrong[k] = mask[k] & ~letters[g*T*4+2*k+1] & (letters[g*T*4+2*k] ^ window[k]);
      end
      always @(posedge clk) d[g] <= ones(wrong) | {6{~audible[g]}};
    end
  endgenerate

  wire [8:0] m01 = least({d[0], 3'd0}, {d[1], 3'd1});
  wire [8:0] m23 = least({d[2], 3'd2}, {d[3], 3'd3});
  wire [8:0] m45 = least({d[4], 3'd4}, {d[5], 3'd5});
  wire [8:0] m67 = least({d[6], 3'd6}, {d[7], 3'd7});
  wire [8:0] m = least(least(m01, m23), least(m45, m67));
  always @(posedge clk) {distance, nearest} <= m;
endmodule

`default_nettype wire
