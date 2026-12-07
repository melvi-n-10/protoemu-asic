// Formal properties for pe_events, included inside the module when FORMAL is defined
// (src/pe_events.v). Proved by k-induction: formal/events.sby. Rule 6 of docs/isa.md §11:
//   1. a set or pulse request (engine or host) makes the flag visible on the next cycle,
//      even if a clear arrives in the same cycle (set wins)
//   2. a clear without set or pulse makes the flag 0 on the next cycle
//   3. a pulse without set is visible for exactly one cycle
//   4. a flag nobody touches keeps its value
//   5. an IRQ bit latches when raised and stays until the host clears it

reg f_past_valid = 1'b0;
always @(posedge clk) f_past_valid <= 1'b1;
always @(*) if (!f_past_valid) assume (!rst_n);

wire [7:0] f_up  = set | host_set | pulse;
wire [7:0] f_clr = clr | host_clr;

always @(posedge clk) if (f_past_valid && $past(f_past_valid) && $past(rst_n)) begin
  assert ((flags & $past(f_up)) == $past(f_up));                           // 1
  assert ((flags & ($past(f_clr) & ~$past(f_up))) == 8'd0);                // 2
  assert (((flags ^ $past(flags)) & ~$past(f_up | f_clr | prev_pulse)) == 8'd0);   // 4
  assert ((irq & $past(irq_set)) == $past(irq_set));                       // 5: raise
  assert ((irq & ($past(irq) & ~$past(irq_clr))) == ($past(irq) & ~$past(irq_clr)));
  assert ((irq & ($past(irq_clr) & ~$past(irq_set))) == 8'd0);             // 5: clear
end

// 3: pulsed at t-2 (no set), nothing at t-1  ->  flag 1 at t-1 and 0 at t
always @(posedge clk)
  if (f_past_valid && $past(f_past_valid) && $past(f_past_valid, 2) && $past(rst_n) && $past(rst_n, 2)) begin
    assert (($past(flags) & ($past(pulse & ~(set | host_set), 2))) == $past(pulse & ~(set | host_set), 2));
    assert ((flags & $past(pulse & ~(set | host_set), 2) & ~$past(f_up)) == 8'd0);
  end

// internal consistency needed for induction: a pending pulse end implies the flag is up
always @(*) if (f_past_valid) assert ((prev_pulse & ~flags) == 8'd0);

always @(posedge clk) if (f_past_valid && rst_n) begin
  cover ($past(pulse[3] & ~(set[3] | host_set[3])) && flags[3]);
  cover (irq == 8'hFF);
end
