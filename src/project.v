/*
 * Copyright (c) 2026 Melvin Biju
 * SPDX-License-Identifier: Apache-2.0
 *
 * ProtoEmu top: firmware-programmable protocol emulator (2 engines).
 *
 * Logical pins (docs/isa.md section 5):
 *   P0-P7   uio[7:0]            bidirectional (push-pull or open-drain per pin)
 *   P8-P12  in ui[4:0], out uo[4:0]   split pins
 *   P13     out uo[5]
 *   P14     out uo[6]           (or the host IRQ line, global CFG bit 0)
 * Host SPI target (mode 0, SCK <= clk/10):
 *   ui[7] CS_N, ui[6] SCK, ui[5] MOSI, uo[7] MISO
 * All inputs go through 2-flop synchronizers.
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

  wire [12:0] pins_s;
  wire [2:0]  host_s;   // {cs_n, sck, mosi}
  pe_sync #(.W(13)) sync_pins (.clk(clk), .rst_n(rst_n), .d({ui_in[4:0], uio_in}), .q(pins_s));
  pe_sync #(.W(3))  sync_host (.clk(clk), .rst_n(rst_n), .d(ui_in[7:5]), .q(host_s));

  wire [15:0] pins_out, pins_oe;
  wire        miso, irq, irq_on_p14;

  pe_core u_core (
      .clk(clk), .rst_n(rst_n),
      .pins_in({3'b000, pins_s}), .pins_out(pins_out), .pins_oe(pins_oe),
      .host_sck(host_s[1]), .host_mosi(host_s[0]), .host_csn(host_s[2]),
      .host_miso(miso), .irq_out(irq), .irq_on_p14(irq_on_p14));

  assign uio_out = pins_out[7:0];
  assign uio_oe  = pins_oe[7:0];
  assign uo_out  = {miso, (irq_on_p14 ? irq : pins_out[14]), pins_out[13:8]};

  wire _unused = &{ena, pins_out[15], pins_oe[15:8], 1'b0};

endmodule
