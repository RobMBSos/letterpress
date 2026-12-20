// Copyright (c) 2026 The Letterpress authors
// SPDX-License-Identifier: Apache-2.0
//
// The board around the chip for the page: a 60 MHz clock, a host on the SPI port, and two
// wires that leave the chip on P8 and P9 and come back to it damaged. The chip itself is the
// Verilog in src/, translated by Verilator. Nothing here knows about letters.
#include <cstdint>
#include <cstring>
#include <pthread.h>
#include <sched.h>
#include "Vchip.h"
#include "Vchip___024root.h"
#include "verilated.h"

#define API extern "C" __attribute__((used, visibility("default")))
#define VOICE(name) tt_um_letterpress__DOT__threads__DOT__voices__BRA__1__KET____DOT__v__DOT__##name

namespace {
VerilatedContext context;
Vchip *chip;
constexpr int LONGEST = 1 << 21, LATE = 64, MARKS = 1 << 15;
uint8_t trace[LONGEST];       // bit 0 and 1: wires A and B as said, 2 and 3: as they arrive
uint8_t pins[2][LONGEST];     // every pin, for a replay elsewhere: ui_in at each clock, and uo_out before it
int32_t marks[MARKS][3];      // clock, letter, wrong ticks | 256 if legal | 512 if it is a lock
int clocks, marked;
uint32_t seed;
int tick, hits, shake;        // clocks per tick, hits per 10,000 ticks, largest shift of an edge

uint32_t dice() {
  seed ^= seed << 13; seed ^= seed >> 17; seed ^= seed << 5;
  return seed;
}

struct Wire {
  uint8_t past[LATE];         // levels that still have to arrive
  bool last, flipped;
  int moved;
  void clear() { memset(past, 1, LATE); last = true; flipped = false; moved = 0; }
  // Every edge arrives `shake` clocks late, give or take up to `shake`. A hit turns one tick over.
  bool pass(bool level, int now) {
    if (level != last) {
      last = level;
      moved = shake ? int(dice() % (2 * shake + 1)) : 0;
    }
    for (int k = moved; k < LATE; k++) past[(now + k) % LATE] = level;
    if (now % tick == 0) flipped = hits && int(dice() % 10000) < hits;
    return past[now % LATE] ^ flipped;
  }
} wire[2];

void step() {
  int out = chip->uo_out >> 2 & 3;
  int in = wire[0].pass(out & 1, clocks) | wire[1].pass(out >> 1 & 1, clocks) << 1;
  chip->ui_in = (chip->ui_in & 7) | in << 3 | 0xe0;
  if (clocks < LONGEST) {
    trace[clocks] = out | in << 2;
    pins[0][clocks] = chip->ui_in;
    pins[1][clocks] = chip->uo_out;
  }
  auto &r = *chip->rootp;
  if (marked < MARKS && (r.VOICE(judge) || r.VOICE(locks))) {
    bool lock = r.VOICE(locks);
    marks[marked][0] = clocks;
    marks[marked][1] = lock ? r.VOICE(b1) : r.VOICE(heard);
    marks[marked][2] = lock ? r.VOICE(d1) | 512 : r.VOICE(gap) | r.VOICE(legal) << 8;
    marked++;
  }
  chip->clk = 1; chip->eval();
  chip->clk = 0; chip->eval();
  clocks++;
}
void host(int bits) { chip->ui_in = (chip->ui_in & ~7) | bits; }
}  // namespace

API void power_up() {
  delete chip;
  chip = new Vchip(&context);
  clocks = marked = 0;
  tick = 8; hits = shake = 0; seed = 1;
  for (auto &w : wire) w.clear();
  chip->ena = 1; chip->uio_in = 0xff; chip->ui_in = 0xfc; chip->clk = 0; chip->rst_n = 0;
  for (int k = 0; k < 10; k++) step();
  chip->rst_n = 1;
  for (int k = 0; k < 10; k++) step();
}
API void run(int n) { while (n-- > 0) step(); }
API void damage(int clocks_per_tick, int per_10000, int edges, uint32_t s) {
  tick = clocks_per_tick; hits = per_10000; shake = edges; seed = s | 1;
}
API void chip_select(int on) {
  if (!on) run(3);            // the last bit ends before the select does
  host(on ? 0 : 4);
  run(3);
}
API int word(int w) {         // one word each way at 10 MHz, most significant bit first
  int got = 0;
  for (int k = 15; k >= 0; k--) {
    int bit = (w >> k & 1) << 1;
    host(bit); run(3);
    got = got << 1 | (chip->uo_out & 1);
    host(bit | 1); run(3);
  }
  host(0);
  return got;
}
API int now() { return clocks; }
API int heard() { return marked; }
API uint8_t *tape() { return trace; }
API uint8_t *pin_tape(int outputs) { return pins[outputs]; }
API int32_t *letters() { return &marks[0][0]; }

// Verilator asks which processors it may use. A page has one thread.
extern "C" {
int sched_getcpu() { return 0; }
int pthread_getaffinity_np(pthread_t, size_t, cpu_set_t *) { return 1; }
int pthread_setaffinity_np(pthread_t, size_t, const cpu_set_t *) { return 1; }
}
