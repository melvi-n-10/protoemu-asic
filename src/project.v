/*
 * Copyright (c) 2026 Melvin Biju
 * SPDX-License-Identifier: Apache-2.0
 *
 * ProtoEmu - M0 placeholder top.
 * An 8-bit counter on uo_out that only advances while ui_in[0] is high.
 * Its only purpose is to prove the template flow end-to-end (RTL test,
 * GDS, precheck, gate-level test) with a design that really uses rst_n.
 * Replaced by the protocol engine from M1 onward.
 */

`default_nettype none

module tt_um_melvi_n_10_protoemu (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // IOs: Input path
    output wire [7:0] uio_out,  // IOs: Output path
    output wire [7:0] uio_oe,   // IOs: Enable path (active high: 0=input, 1=output)
    input  wire       ena,      // always 1 when the design is powered, so you can ignore it
    input  wire       clk,      // clock
    input  wire       rst_n     // reset_n - low to reset
);

  reg [7:0] count;

  // Synchronous reset: ASIC flops power up in an unknown state.
  always @(posedge clk) begin
    if (!rst_n)
      count <= 8'd0;
    else if (ui_in[0])
      count <= count + 8'd1;
  end

  assign uo_out  = count;
  assign uio_out = 8'd0;
  assign uio_oe  = 8'd0;

  // List all unused inputs to prevent warnings
  wire _unused = &{ena, ui_in[7:1], uio_in, 1'b0};

endmodule
