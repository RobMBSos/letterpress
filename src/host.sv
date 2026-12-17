// Copyright (c) 2026 The Letterpress authors
// SPDX-License-Identifier: Apache-2.0
`default_nettype none

// Host port. SPI mode 0, most significant bit first, 16 bit words, sampled by the system
// clock. A transfer is one header and then any number of words:
//
//   header  [15:14] space: 0 program, 1 data, 2 mailbox, 3 control
//           [13]    1 to read, 0 to write
//           [11:0]  address, which counts up after each word except in the mailbox space
//
// A read returns one word without meaning after the header, then the data.
// Output bits change after the rising edge of the clock, so the host has almost a full
// period to read them.
//
// Control space:
//   0     run bits [3:0], core reset [4]
//   1     read only: halted [15:12], word for the host [11:8], input still full [7:4], busy [3:0]
//   2     interrupt mask: halted [7:4], word for the host [3:0]
//   3     errors, cleared by writing ones: [0] memory access lost, [1] mailbox was full
//   4-7   start address of each thread
//   8-11  read only: last letter heard [10:8], wear [5:0] of each voice
//   12    read only: 4c50
module host (
    input  wire        clk,
    input  wire        rst,
    input  wire        sck,
    input  wire        mosi,
    input  wire        cs_n,
    output wire        miso,
    output reg         irq,
    // memories: a request stays up until it is granted, read data comes one clock later
    output reg         m_req,
    output reg         m_data,     // 0 program, 1 data
    output reg         m_we,
    output reg  [9:0]  m_addr,
    output reg  [15:0] m_wdata,
    input  wire        m_grant,
    input  wire [15:0] p_rdata,
    input  wire [15:0] d_rdata,
    // control
    output reg  [3:0]  run,
    output reg         core_rst,
    output reg  [35:0] start,
    input  wire [3:0]  halted,
    input  wire [3:0]  busy,
    input  wire [23:0] wear,
    input  wire [11:0] last,
    // mailboxes
    output reg  [3:0]  in_v,
    output reg  [63:0] in_d,
    input  wire [3:0]  in_take,
    input  wire [3:0]  out_v,
    input  wire [63:0] out_d,
    output reg  [3:0]  out_take
);
  reg [2:0] sck_s;
  reg [1:0] mosi_s, cs_s;
  always @(posedge clk) begin
    sck_s  <= {sck_s[1:0], sck};
    mosi_s <= {mosi_s[0], mosi};
    cs_s   <= {cs_s[0], cs_n};
  end
  wire off = cs_s[1];
  wire rise = sck_s[1] && !sck_s[2] && !off;

  reg  [3:0]  count;
  reg  [14:0] sh_in;
  reg  [15:0] sh_out;
  reg         headed, dummy, reading;
  reg  [1:0]  space;
  reg  [11:0] addr;
  wire [15:0] word = {sh_in, mosi_s[1]};
  wire        whole = rise && count == 4'd15;
  assign miso = sh_out[15];

  // What the next read returns. Memory words wait in `hold`.
  reg  [15:0] hold;
  reg         m_back, m_back_data;
  reg  [1:0]  errors;
  reg  [7:0]  irq_mask;
  reg  [15:0] report;
  wire [1:0]  th = addr[1:0];
  always @*
    case (addr[3:0])
      0: report = {11'd0, core_rst, run};
      1: report = {halted, out_v, in_v, busy};
      2: report = {8'd0, irq_mask};
      3: report = {14'd0, errors};
      4, 5, 6, 7: report = {7'd0, start[th*9+:9]};
      8, 9, 10, 11: report = {5'd0, last[th*3+:3], 2'd0, wear[th*6+:6]};
      12: report = 16'h4c50;
      default: report = 16'd0;
    endcase
  wire [15:0] reply = space[1] ? (space[0] ? report : out_d[th*16+:16]) : hold;

  always @(posedge clk) begin
    out_take <= 0;
    irq <= |({halted, out_v} & irq_mask);
    in_v <= in_v & ~in_take;
    m_back <= m_req && m_grant && !m_we;
    m_back_data <= m_data;
    if (m_back) hold <= m_back_data ? d_rdata : p_rdata;
    if (m_req && m_grant) m_req <= 0;
    if (off) begin
      count <= 0;
      headed <= 0;
      dummy <= 0;
      sh_out <= 0;
    end else if (rise) begin
      count <= count + 4'd1;
      sh_in <= {sh_in[13:0], mosi_s[1]};
      sh_out <= {sh_out[14:0], 1'b0};
      // A mailbox word is taken when its first bit has been read, never ahead of time.
      if (headed && reading && !dummy && space == 2'd2 && count == 0) out_take[th] <= 1;
      if (whole) begin
        if (!headed) begin
          headed <= 1;
          dummy <= word[13];
          space <= word[15:14];
          reading <= word[13];
          addr <= word[11:0];
          if (word[13] && !word[15]) begin
            m_req <= 1;
            m_we <= 0;
            m_data <= word[14];
            m_addr <= word[9:0];
            if (m_req && !m_grant) errors[0] <= 1;
          end
        end else if (reading) begin
          dummy <= 0;
          sh_out <= reply;
          if (space != 2'd2) addr <= addr + 12'd1;
          if (!space[1]) begin
            m_req <= 1;
            m_addr <= addr[9:0] + 10'd1;
            if (m_req || m_back) errors[0] <= 1;
          end
        end else begin
          if (space != 2'd2) addr <= addr + 12'd1;
          case (space)
            0, 1: begin
              m_req <= 1;
              m_we <= 1;
              m_data <= space[0];
              m_addr <= addr[9:0];
              m_wdata <= word;
              if (m_req && !m_grant) errors[0] <= 1;
            end
            2: begin
              if (in_v[th] && !in_take[th]) errors[1] <= 1;
              else begin
                in_v[th] <= 1;
                in_d[th*16+:16] <= word;
              end
            end
            3:
              case (addr[3:0])
                0: {core_rst, run} <= word[4:0];
                2: irq_mask <= word[7:0];
                3: errors <= errors & ~word[1:0];
                4, 5, 6, 7: start[th*9+:9] <= word[8:0];
                default: ;
              endcase
          endcase
        end
      end
    end
    if (rst) begin
      run <= 0;
      core_rst <= 0;
      start <= 0;
      irq_mask <= 0;
      errors <= 0;
      m_req <= 0;
      m_back <= 0;
    end
    if (rst || core_rst) in_v <= 0;
  end
endmodule

`default_nettype wire
