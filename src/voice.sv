// Copyright (c) 2026 The Letterpress authors
// SPDX-License-Identifier: Apache-2.0
`default_nettype none

// One voice. It says letters on two wires, hears letters on two wires, and spells data
// bits through one 16 state table that works in both directions.
//
// Configuration: 48 words of latches (8 letters of 4 words, then 16 table words) and
// 11 registers. Everything else is ordinary flip-flops on clk.
module voice (
    input  wire        clk,
    input  wire        rst,
    // configuration, one word per clock
    input  wire        cfg_we,
    input  wire [5:0]  cfg_a,
    input  wire [15:0] cfg_d,
    // pins
    input  wire [15:0] pin,
    output wire [3:0]  say_a,
    output wire [3:0]  say_b,
    output reg         a_o,
    output reg         a_oe,
    output reg         b_o,
    output reg         b_oe,
    // commands from the thread: the SAY, SPELL, READ or HUNT instruction word
    input  wire        cmd_v,
    output wire        cmd_r,
    input  wire [15:0] cmd,
    input  wire        tx_we,
    input  wire        tx_hi,
    input  wire        crc_start,
    input  wire        state_set,
    input  wire        abort,      // a level: nothing starts while it is high
    output wire        busy,
    // result of the last listening command
    input  wire        res_take,
    output reg         res_v,
    output reg  [31:0] res_d,
    output reg         res_bad,
    output reg  [2:0]  res_last,
    output reg  [5:0]  res_n,
    output reg  [5:0]  wear,       // largest distance since the last lock
    output reg  [31:0] crc,
    output wire        crc_ok,
    input  wire        brk_clr,
    output reg         brk
);
  // ---- configuration ---------------------------------------------------------------
  reg  [511:0] letters;
  reg  [255:0] spelling;
  reg  [31:0]  mask;
  reg  [7:0]   audible;
  reg  [3:0]   calm;
  // Bit 15 of c0 and bits 9:8 of c1 are spare: they can be written and nothing reads them.
  /* verilator lint_off UNUSEDSIGNAL */
  reg  [15:0]  rate, c0, c1, pins, poly_l, poly_h, residue_l, residue_h;
  /* verilator lint_on UNUSEDSIGNAL */

  // A latch opens in the low half of the clock after the write, with stable address and data.
  reg        we_q;
  reg [5:0]  a_q;
  reg [15:0] d_q;
  always @(posedge clk) begin
    we_q <= cfg_we && !rst;
    a_q  <= cfg_a;
    d_q  <= cfg_d;
  end
  genvar w;
  generate
    for (w = 0; w < 48; w = w + 1) begin : store
      wire open = we_q && a_q == w && !clk;
      if (w < 32) begin : l
        always_latch if (open) letters[w*16+:16] = d_q;
      end else begin : s
        always_latch if (open) spelling[(w-32)*16+:16] = d_q;
      end
    end
  endgenerate
  always @(posedge clk)
    if (rst) begin
      rate <= 0; c0 <= 0; c1 <= 0; pins <= 16'hffff; mask <= 32'hffffffff; audible <= 0; calm <= 0;
      poly_l <= 0; poly_h <= 0; residue_l <= 0; residue_h <= 0;
    end else if (cfg_we && cfg_a[5:4] == 2'b11)
      case (cfg_a[3:0])
        0:  rate <= cfg_d;
        1:  c0 <= cfg_d;
        2:  pins <= cfg_d;
        3:  poly_l <= cfg_d;
        4:  poly_h <= cfg_d;
        5:  c1 <= cfg_d;
        6:  residue_l <= cfg_d;
        7:  residue_h <= cfg_d;
        8:  mask[15:0] <= cfg_d;
        9:  mask[31:16] <= cfg_d;
        10: {calm, audible} <= cfg_d[11:0];
        default: ;
      endcase

  wire [3:0] length = c0[3:0];        // ticks per letter, minus one
  wire [3:0] most = c0[7:4];          // largest distance that still counts as the letter
  wire       track = c0[8];
  wire       drain_a = c0[9], drain_b = c0[10];
  wire [1:0] tick_from = c0[12:11];   // 0 rate, 1 rise, 2 fall, 3 both edges of the tick pin
  wire       msb = c0[13];
  wire       crc_inv = c0[14];
  wire [3:0] lag = c1[7:4];           // clocks from saying a tick to seeing it on the pins
  assign say_a = pins[3:0];
  assign say_b = pins[7:4];
  wire in_a = pin[pins[11:8]], in_b = pin[pins[15:12]];
  wire in_t = pin[c1[3:0]], in_k = pin[c1[13:10]];

  // ---- break: CS_n rise, or a data edge while the clock is high --------------------
  reg  in_t_q, in_k_q, chosen;       // chosen: the pins changed, so there is no edge yet
  always @(posedge clk) begin
    in_t_q <= in_t;
    in_k_q <= in_k;
    chosen <= cfg_we && cfg_a == 6'd53;
  end
  wire broken = c1[14] && !chosen && (c1[15] ? (in_t && in_t_q && in_k != in_k_q) : (in_k && !in_k_q));
  wire clear = rst || abort || broken;

  // ---- commands: one active and one waiting ----------------------------------------
  reg        q_v, act;
  reg [15:0] q, op;
  reg [5:0]  left;                    // letters or bits still to go
  reg [4:0]  owed;                    // said letters whose echo has not been judged
  assign cmd_r = !q_v;
  wire hunting = act && op[13:12] == 2'd3;
  wire reading = act && op[13:12] == 2'd2;
  wire talking = act && !op[13];
  wire spelled = op[12];
  wire echo = spelled ? op[6] : op[9];
  wire listening = hunting || reading || (talking && echo);

  // ---- sending side of the speller -------------------------------------------------
  reg  [3:0]  st_tx, st_rx;
  reg  [31:0] tx, rx, tx_next;
  // Table rows are registered, so a letter must last at least two clocks.
  // Bit 15 of a table row is spare.
  /* verilator lint_off UNUSEDSIGNAL */
  reg  [15:0] row, row_h;
  /* verilator lint_on UNUSEDSIGNAL */
  always @(posedge clk) begin
    row   <= spelling[st_tx*16+:16];
    row_h <= spelling[st_rx*16+:16];
  end
  wire        send_crc = op[4];
  wire        tbit = send_crc ? crc[31] ^ crc_inv : (msb ? tx[31] : tx[0]);
  wire [2:0]  t_letter = tbit ? row[9:7] : row[2:0];
  wire [3:0]  t_state = tbit ? row[13:10] : row[6:3];
  wire        takes = row[14];        // 0 marks a stuffed letter that carries no data bit
  // A stuffed letter belongs to the command that made it necessary, also after the last bit.
  reg         stuff;                  // the next letter is a stuffed one
  wire [15:0] take_bits;
  generate
    for (w = 0; w < 16; w = w + 1) begin : rows
      assign take_bits[w] = spelling[w*16+14];
    end
  endgenerate
  wire        unsaid = left != 0 || stuff;

  // ---- player ----------------------------------------------------------------------
  reg  [2:0]  cur;
  reg  [3:0]  pos;
  reg         playing;
  reg  [15:0] phase;
  wire [16:0] phase_n = {1'b0, phase} + {1'b0, rate};
  wire [63:0] drawing = letters[cur*64+:64];
  wire [3:0]  code = {drawing[32+pos*2+:2], drawing[pos*2+:2]};
  // A released wire that must read high first. Registered, so a letter with a waiting
  // tick needs at least two clocks per tick.
  reg         held;
  wire        edge_t = tick_from == 1 ? (in_t & !in_t_q) : tick_from == 2 ? (!in_t & in_t_q) : (in_t ^ in_t_q);
  wire        tick = !held && (tick_from == 0 ? (rate == 0 || phase_n[16]) : edge_t);
  wire        start = talking && unsaid && (!playing || (tick && pos == 0));
  wire        ends = tick && playing && pos == 0;
  always @(posedge clk) begin
    held <= !clear && playing && !tick && ((code[1:0] == 2'b11 && !in_a) || (code[3:2] == 2'b11 && !in_b));
    if (clear) begin
      phase <= 0; playing <= 0; pos <= 0; cur <= 0;
      a_oe <= 0; b_oe <= 0; a_o <= 1; b_o <= 1;
    end else begin
      phase <= (held || (start && !playing)) ? 16'd0 : phase_n[15:0];
      if (start) begin
        playing <= 1;
        pos <= length;
        cur <= spelled ? t_letter : op[8:6];
      end else if (tick && playing) begin
        if (pos == 0) playing <= 0;
        else pos <= pos - 1;
      end
      if (playing) begin
        case (code[1:0])
          0: begin a_o <= 0; a_oe <= 1; end
          1: begin a_o <= 1; a_oe <= !drain_a; end
          default: a_oe <= 0;
        endcase
        case (code[3:2])
          0: begin b_o <= 0; b_oe <= 1; end
          1: begin b_o <= 1; b_oe <= !drain_b; end
          default: b_oe <= 0;
        endcase
      end
    end
  end

  // ---- hearing: ticks move by `lag` clocks to line up with the synchronised pins ----
  reg  [15:0] tick_d, ends_d;
  wire        own_time = tick_from == 0 && (talking || owed != 0 || playing) && lag != 0;
  wire        h_tick = own_time ? tick_d[lag-4'd1] : tick;
  wire        h_ends = (tick_from == 0 && lag != 0) ? ends_d[lag-4'd1] : ends;
  reg  [31:0] window;
  reg  [2:0]  h_tick_q, h_ends_q;     // two clocks of matcher, one of sampling
  always @(posedge clk)
    if (rst) begin
      tick_d <= 0; ends_d <= 0; h_tick_q <= 0; h_ends_q <= 0; window <= 0;
    end else begin
      tick_d <= {tick_d[14:0], tick};
      ends_d <= {ends_d[14:0], ends};
      h_tick_q <= {h_tick_q[1:0], h_tick};
      h_ends_q <= {h_ends_q[1:0], h_ends};
      if (h_tick) window <= {window[30:16], in_b, window[14:0], in_a};
    end
  wire t3 = h_tick_q[2], e3 = h_ends_q[2];
  wire [2:0] b0;
  wire [5:0] d0;
  hear matcher (
      .clk(clk), .letters(letters), .window(window), .mask(mask), .audible(audible),
      .nearest(b0), .distance(d0)
  );

  // Tracking: the best of the last three ticks, then the phase moves by one tick.
  reg [2:0] b1, b2;
  reg [5:0] d1, d2;
  always @(posedge clk)
    if (rst) begin
      d1 <= 63; d2 <= 63; b1 <= 0; b2 <= 0;
    end else if (t3) begin
      d1 <= d0; b1 <= b0; d2 <= d1; b2 <= b1;
    end
  wire early = track && d2 < d1 && d2 <= d0;
  wire late = track && d0 < d1 && !early;
  // Calm: the phase waits for enough votes, and only raw letters take the best of three.
  wire ontime = calm != 0 && !op[6];
  wire [2:0] best = !track ? b0 : ontime ? b1 : early ? b2 : late ? b0 : b1;
  wire [5:0] best_gap = !track ? d0 : ontime ? d1 : early ? d2 : late ? d0 : d1;
  reg  signed [4:0] votes;            // above zero: the letters come late
  wire signed [4:0] votes_n = late ? votes + 5'sd1 : early ? votes - 5'sd1
                            : votes > 0 ? votes - 5'sd1 : votes < 0 ? votes + 5'sd1 : votes;
  wire moves = calm == 0 || votes_n == $signed({1'b0, calm}) || votes_n == -$signed({1'b0, calm});

  reg  [2:0] res_seen;                // last letter heard
  // A result that came in the last two clocks: the program that pops now read the one before.
  reg        res_new, res_newer;
  reg  [5:0] n;                       // bits heard by this command
  reg  [4:0] wait_n;                  // ticks until the next letter is due
  wire       locks = hunting && t3 && (track
                 ? (d1 <= {2'd0, op[3:0]} && d1 <= d0 && op[4+b1])
                 : (d0 <= {2'd0, op[3:0]} && op[4+b0]));
  wire       judge = reading ? (t3 && wait_n == 0) : (talking && echo && e3 && owed != 0);
  wire [2:0] heard = reading ? best : b0;
  wire [5:0] gap = reading ? best_gap : d0;

  // ---- hearing side of the speller ---------------------------------------------------
  wire        takes_h = row_h[14];
  wire        is0 = heard == row_h[2:0];
  wire        is1 = heard == row_h[9:7] && takes_h;
  wire        raw = (reading && op[6]) || (talking && !spelled);
  wire        pair = reading && op[6] && op[4];      // SYNC: until letter p and then q
  wire        pair_hit = heard == op[2:0] && res_seen == op[11:9];
  wire        legal = (is0 || is1 || raw) && gap <= {2'd0, most};
  wire        rbit = !is0;
  wire        got = judge && legal && !raw && takes_h && (reading || (spelled && echo));
  wire [31:0] rx_n = msb ? {rx[30:0], rbit} : {rbit, rx[31:1]};
  wire        last_one = left == 1 && (got || raw);
  wire        done = judge && ((reading && (!legal || (pair ? pair_hit : last_one)))
                  || (talking && echo && (!legal || (!unsaid && owed == 1))));
  wire        cut = broken && act && listening;

  // ---- sequencing --------------------------------------------------------------------
  wire tstep = start && spelled && takes;
  // A plain sending command hands over without a gap.
  wire chain = talking && !unsaid && !echo && !q[13] && !(q[12] ? q[6] : q[9]);
  // After a bad echo the letter on the wires still ends, and nobody judges it.
  wire take = q_v && (act ? chain : owed == 0);
  wire load = take && q[13:12] == 2'd1;
  assign busy = act || q_v || playing || owed != 0;

  always @(posedge clk) begin
    if (clear) begin
      q_v <= 0; act <= 0; left <= 0; stuff <= 0; owed <= 0; wait_n <= 0;
      if (rst) begin
        st_tx <= 0; st_rx <= 0; votes <= 0; res_seen <= 0; n <= 0; wear <= 0; op <= 0; q <= 0;
      end
    end else begin
      if (cmd_v && cmd_r) begin
        q <= cmd;
        q_v <= 1;
      end
      if (take) begin
        op <= q;
        q_v <= 0;
        act <= 1;
        left <= q[13:12] == 2'd3 ? 6'd1 : q[13:12] == 2'd0 ? {4'd0, q[11:10]} + 6'd1 : {1'b0, q[11:7]} + 6'd1;
        n <= 0;
      end else if (talking && !unsaid && !playing && owed == 0) act <= 0;
      if (start) begin
        if (spelled) begin
          st_tx <= t_state;
          stuff <= !take_bits[t_state];
          if (takes) left <= left - 1;
        end else begin
          left <= left - 1;
          op[8:0] <= {op[5:0], 3'd0};
        end
      end
      owed <= owed + {4'd0, start} - {4'd0, e3 && owed != 0};
      if (hunting) begin
        if (locks) begin
          act <= 0;
          res_seen <= track ? b1 : b0;
          wear <= 0;
          votes <= 0;
          wait_n <= {1'b0, length};
          st_rx <= st_tx;
        end
      end else if (t3 && wait_n != 0) wait_n <= wait_n - 1;
      if (judge) begin
        res_seen <= heard;
        if (gap > wear) wear <= gap;
        if (reading) begin
          wait_n <= !moves ? {1'b0, length} : early ? {1'b0, length} - 5'd1 : late ? {1'b0, length} + 5'd1 : {1'b0, length};
          votes <= moves ? 5'sd0 : votes_n;
        end
        if (!legal) begin
          act <= 0;
          left <= 0;
          stuff <= 0;
          q_v <= 0;
        end else if (reading || spelled) begin
            if (!raw) st_rx <= rbit ? row_h[13:10] : row_h[6:3];
            if (raw) begin
              if (pair) begin
                if (pair_hit) act <= 0;
              end else begin
                left <= left - 1;
                if (left == 1) act <= 0;
              end
            end
            if (got) begin
              n <= n + 1;
              if (reading) begin
                left <= left - 1;
                if (left == 1) act <= 0;
              end
            end
        end
      end
      if (state_set) begin
        st_tx <= cmd[3:0];
        st_rx <= cmd[3:0];
      end
    end
  end

  // ---- data, results, CRC and break flag ---------------------------------------------
  wire        crc_bit = reading ? rbit : tbit;
  wire [31:0] crc_n = {crc[30:0], 1'b0} ^ ((crc[31] ^ crc_bit) ? {poly_h, poly_l} : 32'd0);
  assign crc_ok = crc == {residue_h, residue_l};
  always @(posedge clk) begin
    if (rst || brk_clr) brk <= 0;
    else if (broken) brk <= 1;
    if (rst) tx_next <= 0;
    else if (tx_we) begin
      if (tx_hi) tx_next[31:16] <= cmd;
      else tx_next[15:0] <= cmd;
    end
    if (load) tx <= tx_next;
    else if (tstep && !send_crc) tx <= msb ? {tx[30:0], 1'b0} : {1'b0, tx[31:1]};
    if (rst) rx <= 0;
    else if (got) rx <= rx_n;
    if (rst || abort) res_v <= 0;
    else if (done || cut) begin
      res_v <= 1;
      res_d <= got ? rx_n : rx;
      res_bad <= cut || !legal;
      res_last <= cut ? 3'd7 : heard;
      res_n <= n + {5'd0, got};
    end else if (res_take && !res_new && !res_newer) res_v <= 0;
    // A thread reads a result one clock before it takes it: one that arrives in between stays.
    res_new <= done || cut;
    res_newer <= res_new;
    if (crc_start) crc <= cmd[5] ? 32'd0 : ~(32'h7fffffff >> cmd[4:0]);
    else if (tstep && send_crc) crc <= {crc[30:0], 1'b0};
    else if (op[5] && (reading ? got : tstep)) crc <= crc_n;
  end
endmodule

`default_nettype wire
