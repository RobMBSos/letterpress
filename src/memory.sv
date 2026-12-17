// Copyright (c) 2026 The Letterpress authors
// SPDX-License-Identifier: Apache-2.0
`default_nettype none

// The two IHP memory macros, with their test ports tied off. Data is valid one clock
// after the address and keeps its value until the next read.
module memory_512 (
    input  wire        clk,
    input  wire        en,
    input  wire        we,
    input  wire [8:0]  addr,
    input  wire [15:0] wdata,
    output wire [15:0] rdata
);
  RM_IHPSG13_1P_512x16_c2_bm_bist sram (
      .A_CLK(clk), .A_MEN(en), .A_WEN(we), .A_REN(!we), .A_ADDR(addr), .A_DIN(wdata),
      .A_DLY(1'b1), .A_DOUT(rdata), .A_BM(16'hffff),
      .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0), .A_BIST_REN(1'b0),
      .A_BIST_ADDR(9'd0), .A_BIST_DIN(16'd0), .A_BIST_BM(16'd0)
  );
endmodule

module memory_1024 (
    input  wire        clk,
    input  wire        en,
    input  wire        we,
    input  wire [9:0]  addr,
    input  wire [15:0] wdata,
    output wire [15:0] rdata
);
  RM_IHPSG13_1P_1024x16_c2_bm_bist sram (
      .A_CLK(clk), .A_MEN(en), .A_WEN(we), .A_REN(!we), .A_ADDR(addr), .A_DIN(wdata),
      .A_DLY(1'b1), .A_DOUT(rdata), .A_BM(16'hffff),
      .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0), .A_BIST_REN(1'b0),
      .A_BIST_ADDR(10'd0), .A_BIST_DIN(16'd0), .A_BIST_BM(16'd0)
  );
endmodule

`default_nettype wire
