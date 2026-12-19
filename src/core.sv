// Copyright (c) 2026 The Letterpress authors
// SPDX-License-Identifier: Apache-2.0
`default_nettype none

// Four threads share one datapath. Each thread runs one instruction every four clocks,
// always in its own slot, so no thread can change the timing of another one.
// Thread n commands voice n. Instructions are listed in docs/ISA.md.
//
//   clock      0              1                      2          3
//   thread n   address out    word and registers     execute    registers written
//                             arrive from memory
//
// The slots make this safe: the next instruction of a thread reads its registers two clocks
// after the last one wrote them. Reading and writing in clocks of their own keeps the thread
// counter, which selects everything, out of the long paths.
module core (
    input  wire        clk,
    input  wire        rst,
    // program memory, read only, one clock of latency
    output wire [8:0]  p_addr,
    output wire        p_free,     // this slot is not used by a thread
    input  wire [15:0] p_data,
    // data memory, one clock of latency
    output reg         d_en,
    output reg         d_we,
    output reg  [9:0]  d_addr,
    output reg  [15:0] d_wdata,
    input  wire [15:0] d_rdata,
    // control from the host
    input  wire [3:0]  run,
    input  wire [35:0] start,      // start address of each thread
    output reg  [3:0]  halted,
    output wire [3:0]  busy,
    output wire [23:0] wear,
    output wire [11:0] last,
    // mailboxes
    input  wire [3:0]  in_v,
    input  wire [63:0] in_d,
    output reg  [3:0]  in_take,
    output reg  [3:0]  out_v,
    output reg  [63:0] out_d,
    input  wire [3:0]  out_take,
    // pins, already synchronised
    input  wire [13:0] pin_i,
    output reg  [13:0] pin_o,
    output reg  [13:0] pin_oe
);
  reg [1:0] slot;                  // thread whose address goes out now
  always @(posedge clk) slot <= rst ? 2'd0 : slot + 2'd1;
  reg [1:0] pre;                   // thread whose word arrives now, slot - 1
  reg [1:0] t;                     // thread that executes now, slot - 2
  always @(posedge clk) begin
    pre <= rst ? 2'd3 : slot;
    t   <= rst ? 2'd2 : pre;
  end

  // ---- thread state ------------------------------------------------------------------
  reg  [8:0]  pc[0:3], link[0:3];
  reg  [15:0] r[0:15];
  reg  [15:0] due[0:3];
  reg  [3:0]  zero, neg, bad, watch, flag, load;
  reg  [1:0]  load_r[0:3];
  reg  [2:0]  seen[0:3];
  reg  [5:0]  bits[0:3];
  reg  [13:0] drive, drive_oe;
  reg  [19:0] clock;
  reg  [15:0] ir;
  assign p_addr = pc[slot];
  assign p_free = !run[slot] || halted[slot];
  reg         fetched, valid;      // the word belongs to the thread that asked for it
  always @(posedge clk) begin
    fetched <= !p_free && !rst;
    valid <= fetched;
    ir <= p_data;
  end
  wire [15:0] now = clock[19:4];
  wire [15:0] pin16 = {2'b11, pin_i};

  // ---- voices ------------------------------------------------------------------------
  reg  [3:0]  cfg_we, cmd_v, tx_we, crc_start, state_set, abort, res_take, brk_clr, expired;
  reg         tx_hi;
  reg  [5:0]  cfg_a;
  reg  [15:0] word;                // shared by commands, configuration and data
  wire [3:0]  cmd_r, res_v, res_bad, brk, crc_ok, a_o, a_oe, b_o, b_oe;
  wire [3:0]  say_a[0:3], say_b[0:3];
  wire [31:0] res_d[0:3], crc[0:3];
  wire [2:0]  res_last[0:3];
  wire [5:0]  res_n[0:3];
  genvar g;
  generate
    for (g = 0; g < 4; g = g + 1) begin : voices
      voice v (
          .clk(clk), .rst(rst),
          .cfg_we(cfg_we[g]), .cfg_a(cfg_a), .cfg_d(word),
          .pin(pin16), .say_a(say_a[g]), .say_b(say_b[g]),
          .a_o(a_o[g]), .a_oe(a_oe[g]), .b_o(b_o[g]), .b_oe(b_oe[g]),
          .cmd_v(cmd_v[g]), .cmd_r(cmd_r[g]), .cmd(word),
          .tx_we(tx_we[g]), .tx_hi(tx_hi),
          .crc_start(crc_start[g]), .state_set(state_set[g]),
          .abort(abort[g] || expired[g] || !run[g]),
          .busy(busy[g]),
          .res_take(res_take[g]), .res_v(res_v[g]), .res_d(res_d[g]), .res_bad(res_bad[g]),
          .res_last(res_last[g]), .res_n(res_n[g]), .wear(wear[g*6+:6]),
          .crc(crc[g]), .crc_ok(crc_ok[g]), .brk_clr(brk_clr[g]), .brk(brk[g])
      );
      assign last[g*3+:3] = res_last[g];
    end
  endgenerate

  // A voice that names a pin owns it. Otherwise the PIN instruction drives it.
  always @* begin
    pin_o  = drive;
    pin_oe = drive_oe;
    for (int i = 0; i < 14; i = i + 1)
      for (int j = 0; j < 4; j = j + 1) begin
        if (say_a[j] == i[3:0]) begin
          pin_o[i]  = a_o[j];
          pin_oe[i] = a_oe[j];
        end
        if (say_b[j] == i[3:0]) begin
          pin_o[i]  = b_o[j];
          pin_oe[i] = b_oe[j];
        end
      end
  end

  // ---- execute -----------------------------------------------------------------------
  localparam SAY = 4'd0, SPELL = 4'd1, READ = 4'd2, HUNT = 4'd3, BR = 4'd4, BL = 4'd5, LDI = 4'd6, ALU = 4'd7,
             LD = 4'd8, ST = 4'd9, MOVE = 4'd10, WAIT = 4'd11, DBNZ = 4'd12, CFG = 4'd13, FLOW = 4'd14, CTL = 4'd15;
  wire [3:0]  code = ir[15:12];
  wire [1:0]  rd = ir[11:10], rs = ir[9:8];
  // Operands, read while the word arrives. FLOW takes its one register from bits 1:0.
  reg  [15:0] a, b, mark;          // mark: the timer of this thread
  reg  [8:0]  here, back;          // its address and its return address
  // Everything else that an instruction may ask is read in the same clock.
  reg         awake, passed, late, full, f_zero, f_neg, f_bad, f_ok, f_in, f_out, f_brk, f_busy, f_res, f_res_bad, f_watch;
  reg  [2:0]  f_seen, f_last;
  reg  [5:0]  f_n;
  reg  [15:0] m;                   // what MOVE brings
  // Only the sign of the difference is used: bit 15 is clear once the timer has reached its mark.
  /* verilator lint_off UNUSEDSIGNAL */
  wire [15:0] age = now - due[pre];
  /* verilator lint_on UNUSEDSIGNAL */
  wire [1:0]  pre_b = p_data[15:12] == 4'd14 ? p_data[1:0] : p_data[9:8];
  always @(posedge clk) begin
    a <= r[{pre, p_data[11:10]}];
    b <= r[{pre, pre_b}];
    mark <= due[pre];
    here <= pc[pre];
    back <= link[pre];
    awake <= run[pre] && !halted[pre];
    passed <= !age[15];            // the timer has reached its mark
    late <= expired[pre];
    full <= !cmd_r[pre] || cmd_v[pre];
    f_zero <= zero[pre];
    f_neg <= neg[pre];
    f_bad <= bad[pre];
    f_ok <= crc_ok[pre];
    f_in <= in_v[pre];
    f_out <= out_v[pre];
    f_brk <= brk[pre];
    f_busy <= busy[pre] || cmd_v[pre];
    f_res <= res_v[pre];
    f_res_bad <= res_bad[pre];
    f_seen <= seen[pre];
    f_last <= res_last[pre];
    f_watch <= watch[pre];
    f_n <= res_n[pre];
    case (p_data[9:6])
      0: m <= res_d[pre][15:0];
      1: m <= res_d[pre][31:16];
      4: m <= in_d[pre*16+:16];
      6: m <= {bad[pre], res_bad[pre] && res_v[pre], res_v[pre], busy[pre] || cmd_v[pre], bits[pre], 3'd0, seen[pre]};
      7: m <= {2'b00, pin_i};
      8: m <= now;
      9: m <= {10'd0, wear[pre*6+:6]};
      10: m <= crc[pre][15:0];
      11: m <= crc[pre][31:16];
      default: m <= 16'd0;
    endcase
  end
  reg         put;                 // result of the last slot, written one clock later
  reg  [3:0]  put_r;
  reg  [15:0] put_d;
  wire [8:0]  next = here + 9'd1;
  wire [8:0]  there = here + {ir[7], ir[7:0]};
  wire [15:0] imm = {{8{ir[7]}}, ir[7:0]};

  reg holds;                       // the condition of BR
  always @*
    case (ir[11:8])
      0: holds = 1;
      1: holds = f_zero;
      2: holds = !f_zero;
      3: holds = f_bad;
      4: holds = !f_bad;
      5: holds = f_ok;
      6: holds = !f_ok;
      7: holds = f_in;
      8: holds = !f_out;
      9: holds = f_neg;
      10: holds = f_brk;
      11: holds = f_busy;
      default: holds = flag[ir[9:8]];
    endcase

  reg [15:0] y;
  always @*
    case (ir[7:4])
      0: y = b;
      1: y = a + b;
      2: y = a - b;
      3: y = a & b;
      4: y = a | b;
      5: y = a ^ b;
      6: y = a << ir[3:0];
      7: y = a >> ir[3:0];
      8: y = a + {{12{ir[3]}}, ir[3:0]};
      9: y = a - b;
      10: y = {b[7:0], b[15:8]};
      default: y = ~b;
    endcase

  reg        stay;                 // the instruction waits and runs again
  always @* begin
    stay = 0;
    case (code)
      SAY, SPELL, READ, HUNT: stay = full;
      MOVE:
        case (ir[9:6])
          0, 1: stay = !f_res && !late;
          2, 3: stay = full;
          4: stay = !f_in;
          5: stay = f_out;
          default: ;
        endcase
      WAIT:
        case (ir[11:10])
          0: stay = pin16[ir[3:0]] != ir[8] && !(ir[9] && passed);
          1: stay = !passed;
          2: stay = !flag[ir[1:0]];
          3: stay = ir[8] ? (!f_brk && !(ir[9] && passed)) : f_busy;
        endcase
      default: ;
    endcase
  end

  wire go = valid && awake && !stay;
  wire [15:0] sum = a + imm;
  always @(posedge clk) begin
    clock <= clock + 20'd1;
    cfg_we <= 0; cmd_v <= 0; tx_we <= 0; crc_start <= 0; state_set <= 0; abort <= 0;
    res_take <= 0; brk_clr <= 0; in_take <= 0; d_en <= 0; d_we <= 0;
    out_v <= out_v & ~out_take;
    expired[t] <= f_watch && passed;
    put <= 0;
    put_r <= {t, rd};
    if (put) r[put_r] <= put_d;
    if (load[slot]) begin
      r[{slot, load_r[slot]}] <= d_rdata;
      load[slot] <= 0;
    end
    if (go) begin
      pc[t] <= next;
      case (code)
        SAY, SPELL, READ, HUNT: begin
          cmd_v[t] <= 1;
          word <= ir;
        end
        BR: if (holds) pc[t] <= there;
        BL: if ((f_seen == ir[10:8]) ^ ir[11]) pc[t] <= there;
        LDI: begin
          put <= 1;
          put_d <= ir[9] ? sum : ir[8] ? {ir[7:0], a[7:0]} : {8'd0, ir[7:0]};
          zero[t] <= ir[9] && sum == 0;
        end
        ALU: begin
          put <= ir[7:4] != 9;
          put_d <= y;
          zero[t] <= y == 0;
          neg[t] <= y[15];
        end
        LD: begin
          d_en <= 1;
          d_addr <= b[9:0] + {4'd0, ir[5:0]};
          load[t] <= 1;
          load_r[t] <= rd;
          put <= ir[7];
          put_r <= {t, rs};
          put_d <= b + 16'd1;
        end
        ST: begin
          d_en <= 1;
          d_we <= 1;
          d_addr <= b[9:0] + {4'd0, ir[5:0]};
          d_wdata <= a;
          put <= ir[7];
          put_r <= {t, rs};
          put_d <= b + 16'd1;
        end
        MOVE:
          case (ir[9:6])
            0, 1: begin
              put <= 1;
              put_d <= m;
              seen[t] <= f_res ? f_last : 3'd7;
              bad[t] <= f_res_bad || !f_res;
              bits[t] <= f_n;
              if (ir[5]) res_take[t] <= 1;
            end
            2, 3: begin
              tx_we[t] <= 1;
              tx_hi <= ir[6];
              word <= a;
            end
            4: begin
              put <= 1;
              put_d <= m;
              in_take[t] <= 1;
            end
            5: begin
              out_v[t] <= 1;
              out_d[t*16+:16] <= a;
            end
            default: begin
              put <= 1;
              put_d <= m;
            end
          endcase
        WAIT:
          case (ir[11:10])
            2: flag[ir[1:0]] <= 0;
            3: if (ir[8]) brk_clr[t] <= 1;
            default: ;
          endcase
        DBNZ: begin
          put <= 1;
          put_d <= a - 16'd1;
          if (a != 1) pc[t] <= there;
        end
        CFG: begin
          cfg_we[t] <= 1;
          cfg_a <= ir[3] ? b[5:0] : ir[9:4];
          word <= a;
        end
        FLOW:
          case (ir[11:10])
            0: pc[t] <= ir[8:0];
            1: begin
              link[t] <= next;
              pc[t] <= ir[8:0];
            end
            2: pc[t] <= back;
            3: begin
              due[t] <= (ir[9] ? mark : now) + b;
              watch[t] <= ir[8];
              expired[t] <= 0;
            end
          endcase
        CTL:
          case (ir[11:8])
            0: halted[t] <= 1;
            1: begin
              crc_start[t] <= 1;
              word <= ir;
            end
            2: begin
              state_set[t] <= 1;
              word <= ir;
            end
            3: abort[t] <= 1;
            4: flag[ir[1:0]] <= 1;
            5: begin
              drive[ir[3:0]] <= ir[4];
              drive_oe[ir[3:0]] <= ir[5];
            end
            default: ;
          endcase
      endcase
    end
    // A stopped thread goes back to its start address with clean state.
    for (int n = 0; n < 4; n = n + 1)
      if (rst || !run[n]) begin
        pc[n] <= start[n*9+:9];
        halted[n] <= 0;
        zero[n] <= 0;
        neg[n] <= 0;
        bad[n] <= 0;
        watch[n] <= 0;
        expired[n] <= 0;
        load[n] <= 0;
        seen[n] <= 0;
        bits[n] <= 0;
      end
    if (rst) begin
      clock <= 0;
      flag <= 0;
      drive <= 14'h3fff;
      drive_oe <= 0;
      out_v <= 0;
    end
  end
endmodule

`default_nettype wire
