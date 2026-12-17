// Copyright (c) 2026 The Letterpress authors
// SPDX-License-Identifier: Apache-2.0
//
// Placed inside the module voice by fv/run.sh, just before its last line, so that it can see
// the registers. src/voice.sv itself is not changed.
`ifdef FORMAL
  reg ran = 0;                       // a reset has happened
  always @(posedge clk) ran <= ran || rst;
  always @* if (!ran) assume (rst);

  // 1. Reset, abort and break let go of both wires on the next clock and leave nothing to do.
  reg cleared = 0;
  always @(posedge clk) cleared <= clear;
  always @* if (cleared) begin
    assert (!a_oe && !b_oe);
    assert (!playing && !act && !q_v);
    assert (!busy);
  end

  // 2. A voice that plays nothing holds the wires as the last letter left them: only a letter moves them.
  reg was_playing = 0;
  reg [3:0] wires = 0;
  always @(posedge clk) begin
    was_playing <= playing && !clear;
    wires <= {a_o, a_oe, b_o, b_oe};
  end
  always @* if (ran && !cleared && !was_playing && !$initstate) assert (wires == {a_o, a_oe, b_o, b_oe});

  // 3. A letter lasts exactly the number of ticks that the configuration gives it.
  reg [4:0] ticks = 0, due_ticks = 0;
  always @(posedge clk) begin
    if (start) begin
      ticks <= 0;
      due_ticks <= {1'b0, length} + 5'd1;
    end else if (tick && playing) ticks <= ticks + 5'd1;
  end
  always @* if (ran && playing) begin
    assert ({1'b0, pos} + ticks + 5'd1 == due_ticks);
    if (ends) assert (ticks + 5'd1 == due_ticks);
  end

  // 4. No counter goes below zero or above its top. Two rules of the manual are used here:
  //    the table and its state change only while the voice is idle, and a letter lasts two clocks.
  reg [3:0] st_was;                  // the state whose row is in the register
  reg       began = 0;               // a letter began in the last clock
  always @(posedge clk) begin
    st_was <= st_tx;
    began <= start && !clear;
  end
  always @* begin
    if (act || q_v) assume (!state_set);
    if (began) assume (!start);
  end
  always @* if (ran && !$initstate) begin
    assert (row == spelling[st_was*16+:16]);
    if (stuff) assert (!take_bits[st_tx] && talking && spelled);
    if (st_was != st_tx && act && !clear) assert (began);
  end
  always @* if (ran && !clear) begin
    if (start) assert (left != 0 || (spelled && stuff));
    if (start && !spelled) assert (left != 0);
    if (start && spelled && takes) assert (left != 0);
    if (reading && !(op[6] && op[4])) assert (left != 0);
    if (hunting) assert (left == 1);
  end

  // 5. Every said letter is judged by its own end. "owed" counts the letters said and not yet
  //    judged: the one that plays, and the ends on their way through the delay of the pins and
  //    the matcher. An abort or a break forgets the letters but not the ends on their way, so a
  //    command that comes too early could be judged by the end of a letter from before.
  //    One more rule of the manual keeps that out: with ticks from the rate, a command comes at
  //    least "lag" clocks after the abort. After an ABORT instruction that is always so up to a
  //    lag of 3, because a thread runs one instruction every four clocks. And words 49 and 53,
  //    which hold the source of the ticks and the lag, change 18 clocks after the last letter.
  reg [4:0]  quiet = 0;              // clocks since the last clear
  reg [15:0] own_d = 0;              // ends of letters said since the last clear
  reg [2:0]  own_q = 0;
  wire       delayed = tick_from == 0 && lag != 0;
  reg [4:0]  flight;
  always @(posedge clk) begin
    quiet <= clear ? 5'd0 : quiet == 31 ? 5'd31 : quiet + 5'd1;
    own_d <= clear ? 16'd0 : {own_d[14:0], ends};
    own_q <= clear ? 3'd0 : {own_q[1:0], delayed ? own_d[lag-4'd1] : ends};
  end
  always @* begin
    flight = {4'd0, playing} + {4'd0, own_q[0]} + {4'd0, own_q[1]} + {4'd0, own_q[2]};
    if (delayed) for (int i = 0; i < 15; i = i + 1) if (i < lag) flight = flight + {4'd0, own_d[i]};
  end
  always @* begin
    if (cfg_we && (cfg_a == 6'd49 || cfg_a == 6'd53)) assume (!busy && !cmd_v && ends_d == 0 && h_ends_q == 0);
`ifndef EARLY
    if (cmd_v && tick_from == 0) assume (quiet >= {1'b0, lag});
`endif
  end
  always @* if (ran && !$initstate) begin
`ifndef EARLY
    // what is on its way and not our own is recent
    for (int i = 0; i < 16; i = i + 1) if (ends_d[i] && !own_d[i]) assert (quiet <= i);
    for (int i = 0; i < 16; i = i + 1) if (own_d[i]) assert (ends_d[i]);
    for (int i = 0; i < 3; i = i + 1) begin
      if (h_ends_q[i] && !own_q[i]) assert (quiet <= i + (delayed ? {1'b0, lag} : 5'd0));
      if (own_q[i]) assert (h_ends_q[i]);
    end
    if (q_v) assert (quiet >= (delayed ? {1'b0, lag} : 5'd0) + 1);
    if (act) assert (quiet >= (delayed ? {1'b0, lag} : 5'd0) + 2);
    if (playing || owed != 0) assert (quiet >= (delayed ? {1'b0, lag} : 5'd0) + 3);
    assert (owed == flight);
`endif
    if (e3 && owed != 0) assert (own_q[2]);
  end

  // The conditions above leave room for real work: these situations are reached.
  reg [3:0] said = 0;
  always @(posedge clk) said <= clear ? 4'd0 : said + {3'd0, ends && said != 15};
  always @* if (ran) begin
    cover (done && legal && spelled && talking && said == 3);      // three letters said, heard and right
    cover (stuff && start);                                       // a stuffed letter
    cover (done && reading && legal);                              // a reading that ends well
    cover (act && quiet < 12 && own_q[2] && lag == 5);             // talking again soon after an abort
  end
`endif
