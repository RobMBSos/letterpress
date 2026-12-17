// Copyright (c) 2026 The Letterpress authors
// SPDX-License-Identifier: Apache-2.0
`default_nettype none

// Letterpress: a protocol chip that you teach an alphabet.
//
//   ui[0] host clock, ui[1] host data in, ui[2] host select, active low
//   uo[0] host data out, uo[1] interrupt
//   uio[0..7] = P0..P7, both directions
//   ui[3..7]  = P8..P12 as inputs, uo[2..7] = P8..P13 as outputs
module tt_um_letterpress (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);
  reg [1:0] rst_s;
  always @(posedge clk) rst_s <= {rst_s[0], !rst_n};
  wire rst = rst_s[1];
  wire core_rst;
  reg  core_rst_q;
  always @(posedge clk) core_rst_q <= rst || core_rst;

  // pins: two flip-flops on the way in
  wire [13:0] pin_o, pin_oe;
  reg  [13:0] pin_1, pin_2;
  always @(posedge clk) begin
    pin_1 <= {1'b1, ui_in[7:3], uio_in};
    pin_2 <= pin_1;
  end
  assign uio_out = pin_o[7:0];
  assign uio_oe = pin_oe[7:0];
  assign uo_out[7:2] = pin_o[13:8] | ~pin_oe[13:8];   // an output that is released reads high

  wire [8:0]  p_addr;
  wire        p_free, d_en, d_we, m_req, m_data, m_we, m_grant;
  wire [9:0]  d_addr, m_addr;
  wire [15:0] p_rdata, d_rdata, d_wdata, m_wdata;
  wire [3:0]  run, halted, busy, in_v, in_take, out_v, out_take;
  wire [35:0] start;
  wire [23:0] wear;
  wire [11:0] last;
  wire [63:0] in_d, out_d;

  // The threads come first. The host takes a fetch slot of a stopped thread, or a clock in
  // which no thread loads or stores.
  wire host_p = m_req && !m_data && p_free;
  wire host_d = m_req && m_data && !d_en;
  assign m_grant = host_p || host_d;
  memory_512 program_memory (
      .clk(clk), .en(host_p || !p_free), .we(host_p && m_we),
      .addr(p_free ? m_addr[8:0] : p_addr), .wdata(m_wdata), .rdata(p_rdata)
  );
  memory_1024 data_memory (
      .clk(clk), .en(d_en || host_d), .we(d_en ? d_we : m_we),
      .addr(d_en ? d_addr : m_addr), .wdata(d_en ? d_wdata : m_wdata), .rdata(d_rdata)
  );

  host port (
      .clk(clk), .rst(rst), .sck(ui_in[0]), .mosi(ui_in[1]), .cs_n(ui_in[2]),
      .miso(uo_out[0]), .irq(uo_out[1]),
      .m_req(m_req), .m_data(m_data), .m_we(m_we), .m_addr(m_addr), .m_wdata(m_wdata), .m_grant(m_grant),
      .p_rdata(p_rdata), .d_rdata(d_rdata),
      .run(run), .core_rst(core_rst), .start(start), .halted(halted), .busy(busy), .wear(wear), .last(last),
      .in_v(in_v), .in_d(in_d), .in_take(in_take), .out_v(out_v), .out_d(out_d), .out_take(out_take)
  );
  core threads (
      .clk(clk), .rst(core_rst_q),
      .p_addr(p_addr), .p_free(p_free), .p_data(p_rdata),
      .d_en(d_en), .d_we(d_we), .d_addr(d_addr), .d_wdata(d_wdata), .d_rdata(d_rdata),
      .run(run), .start(start), .halted(halted), .busy(busy), .wear(wear), .last(last),
      .in_v(in_v), .in_d(in_d), .in_take(in_take), .out_v(out_v), .out_d(out_d), .out_take(out_take),
      .pin_i(pin_2), .pin_o(pin_o), .pin_oe(pin_oe)
  );

  wire unused = &{ena, 1'b0};
endmodule

`default_nettype wire
