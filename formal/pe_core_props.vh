// Formal properties for the pin crossbar in pe_core, included inside the module when FORMAL
// is defined (src/pe_core.v). Proved for every state of the whole core, both engines
// included: formal/core_pins.sby.
//   1. a pin in open-drain mode never drives high, whatever the engines or host do
//   2. a push-pull pin is driven exactly as its owner engine drives it; the other engine
//      has no effect on it
//   3. an open-drain pin pulls low exactly when its owner engine outputs 0 with the pin enabled

integer f_p;
always @(*) begin
  assert ((pins_out & pins_oe & g_open_drain) == 16'd0);                          // 1
  for (f_p = 0; f_p < 16; f_p = f_p + 1) begin
    if (!g_open_drain[f_p]) begin                                                 // 2
      assert (pins_out[f_p] == (g_owner[f_p] ? e_val[1][f_p] : e_val[0][f_p]));
      assert (pins_oe[f_p]  == (g_owner[f_p] ? e_en[1][f_p]  : e_en[0][f_p]));
    end else begin                                                                // 3
      assert (pins_oe[f_p] == (g_owner[f_p] ? (e_en[1][f_p] & ~e_val[1][f_p])
                                            : (e_en[0][f_p] & ~e_val[0][f_p])));
    end
  end
end
