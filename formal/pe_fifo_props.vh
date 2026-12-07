// Formal properties for pe_fifo, included inside the module when FORMAL is defined
// (src/pe_fifo.v). Proved for every reachable state by k-induction: formal/fifo.sby.
//
// What is proved:
//   1. the count never exceeds DEPTH, and empty/full/level agree with it
//   2. a push to a full FIFO without a pop changes nothing; a pop from empty changes nothing
//   3. every word comes out exactly once, in order, unchanged: one word chosen by the solver
//      (any word, at any time) is tracked from push to pop, and it must sit at a consistent
//      position in memory and be the head when it is popped

reg f_past_valid = 1'b0;
always @(posedge clk) f_past_valid <= 1'b1;
always @(*) if (!f_past_valid) assume (!rst_n);       // start from reset

// 1. count and flags
always @(*) if (f_past_valid) begin
  assert (cnt <= DEPTH);
  assert (wr == rd + cnt[AW-1:0]);                     // pointers agree with the count
  assert (empty == (cnt == 0));
  assert (full  == (cnt == DEPTH));
end

// 2. no change on a refused push or pop
always @(posedge clk) if (f_past_valid && $past(f_past_valid) && $past(rst_n)) begin
  if ($past(push && full && !pop))  assert (cnt == $past(cnt) && wr == $past(wr));
  if ($past(pop && empty && !push)) assert (cnt == 0 && rd == $past(rd));
end

// 3. track one word, chosen by the solver, from push to pop
(* anyseq *) wire f_tag;
reg          f_trk = 1'b0;
reg [W-1:0]  f_val;
reg [AW:0]   f_ahead;                                  // words that leave before it
always @(posedge clk) begin
  if (!rst_n) f_trk <= 1'b0;
  else if (f_trk) begin
    if (do_pop) begin
      if (f_ahead == 0) f_trk <= 1'b0;                 // the tracked word leaves
      else f_ahead <= f_ahead - 1'b1;
    end
  end else if (f_tag && do_push) begin
    f_trk   <= 1'b1;
    f_val   <= push_data;
    f_ahead <= cnt - {{AW{1'b0}}, do_pop};
  end
end
always @(*) if (f_past_valid && f_trk) begin
  assert (f_ahead < cnt);                              // still inside the FIFO: not lost
  assert (mem[rd + f_ahead[AW-1:0]] == f_val);         // and unchanged
  if (f_ahead == 0) assert (head == f_val);            // so a pop returns exactly it
end

// non-vacuity: these must be reachable
always @(posedge clk) if (f_past_valid && rst_n) begin
  cover (full);
  cover (f_trk && f_ahead == DEPTH - 1);               // tracked word behind 3 others
  cover ($past(f_trk) && !f_trk && $past(do_pop) && $past(rst_n)); // tracked word popped
end
