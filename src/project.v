/*
 * Copyright (c) 2026 Melvin Biju
 * SPDX-License-Identifier: Apache-2.0
 *
 * ProtoEmu - M1 top: fixed UART transmitter.
 *
 *   ui_in[0]    START  - rising edge sends the byte on uio_in
 *   ui_in[2:1]  BAUD   - 0: 115200, 1: 9600, 2: 1 000 000, 3: 921600 (at 50 MHz)
 *   uio_in[7:0] DATA   - byte to send (all uio pins are inputs)
 *   uo_out[0]   TX     - UART output, idles high
 *   uo_out[1]   BUSY   - high while a frame is being sent
 *
 * All inputs pass through 2-flop synchronizers (2 cycles latency).
 * Replaced by the programmable engine from M3 onward.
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

  // --- synchronize async pins -------------------------------------------
  wire [2:0] ui_s;
  wire [7:0] data_s;
  pe_sync #(.W(3)) sync_ui   (.clk(clk), .rst_n(rst_n), .d(ui_in[2:0]), .q(ui_s));
  pe_sync #(.W(8)) sync_data (.clk(clk), .rst_n(rst_n), .d(uio_in),     .q(data_s));

  // --- rising-edge detect on START --------------------------------------
  reg start_d;
  always @(posedge clk) begin
    if (!rst_n) start_d <= 1'b0;
    else        start_d <= ui_s[0];
  end
  wire start_pulse = ui_s[0] & ~start_d;

  // --- baud select (cycles per bit at 50 MHz) ---------------------------
  reg [12:0] divisor;
  always @(*) begin
    case (ui_s[2:1])
      2'd0:    divisor = 13'd434;   // 115200 (+0.0016%)
      2'd1:    divisor = 13'd5208;  // 9600   (+0.0064%)
      2'd2:    divisor = 13'd50;    // 1 Mbaud (exact)
      default: divisor = 13'd54;    // 921600 (+0.47%)
    endcase
  end

  wire tx, busy;
  uart_tx u_tx (
      .clk(clk), .rst_n(rst_n), .divisor(divisor),
      .start(start_pulse), .data(data_s), .tx(tx), .busy(busy)
  );

  assign uo_out  = {6'b0, busy, tx};
  assign uio_out = 8'd0;
  assign uio_oe  = 8'd0;

  wire _unused = &{ena, ui_in[7:3], 1'b0};

endmodule
