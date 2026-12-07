/*
 * Copyright (c) 2026 Melvin Biju
 * SPDX-License-Identifier: Apache-2.0
 *
 * 8 shared event flags with registered updates (docs/isa.md section 11, rule 6).
 * Inputs are the OR of all engines' requests this cycle.
 *   flags' = (flags & ~clr & ~prev_pulse) | set | pulse
 * A pulse is visible for exactly one cycle unless also set.
 * irq bits latch until the host clears them.
 */

`default_nettype none

module pe_events (
    input  wire       clk,
    input  wire       rst_n,
    input  wire [7:0] set,
    input  wire [7:0] clr,
    input  wire [7:0] pulse,
    input  wire [7:0] irq_set,
    input  wire [7:0] host_set,     // host writes (same timing as engine set)
    input  wire [7:0] host_clr,
    input  wire [7:0] irq_clr,
    output reg  [7:0] flags,
    output reg  [7:0] irq
);

  reg [7:0] prev_pulse;
  wire [7:0] s = set | host_set;

  always @(posedge clk) begin
    if (!rst_n) begin
      flags      <= 8'd0;
      prev_pulse <= 8'd0;
      irq        <= 8'd0;
    end else begin
      flags      <= (flags & ~(clr | host_clr) & ~prev_pulse) | s | pulse;
      prev_pulse <= pulse & ~s;
      irq        <= (irq & ~irq_clr) | irq_set;
    end
  end

`ifdef FORMAL
`include "pe_events_props.vh"
`endif

endmodule
