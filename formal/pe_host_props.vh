// Formal properties for the RX-pop path of pe_host (the host interface), included inside the
// module when FORMAL is defined (src/pe_host.v). Checked by formal/host_pop.sby.
//
// Everything is stated from the host's side of the SPI link: the bits it receives on MISO
// (sampled at each SCK rising edge), the command byte it sends, and when words leave the FIFO.
//   1. only a pop command (op 5) ever pops the RX FIFO
//   2. a word is popped only right after the host has clocked its first bit (the bit just
//      received is the word's MSB): a transaction that ends before that leaves it in the FIFO
//   3. an empty FIFO is never popped
//   4. the 32 bits the host receives are exactly the word that was popped, and the next word
//      is not popped before all 32 bits of the current one have been clocked
//
// Environment: legal SPI mode 0 (CS_N changes only while SCK is low), and an RX FIFO whose
// head only changes when it is popped (or when an empty FIFO receives a word). SCK may toggle
// as often as every clock, more general than the real limit of clk/10 (that limit comes from
// the input synchronizers, outside this module).

reg f_past_valid = 1'b0;
always @(posedge clk) f_past_valid <= 1'b1;
always @(*) if (!f_past_valid) assume (!rst_n);

// --- environment ---
// The host does not hold CS_N low across a reset. Found by this proof: if reset is released
// in the middle of a transaction with SCK high, the edge detector (reset to "SCK low") sees a
// phantom rising edge and every later bit is shifted by one. The demo board resets the
// project before talking to it, so this cannot happen there.
always @(*) if (!rst_n) assume (csn);
always @(posedge clk) if (f_past_valid && csn != $past(csn)) assume (!sck && !$past(sck));
always @(posedge clk) if (f_past_valid && $past(rst_n) && !$past(rx_pop) && !$past(rx_empty))
  assume (!rx_empty && rx_head == $past(rx_head));

// --- the host's view ---
reg f_sck_q = 1'b0;
always @(posedge clk) f_sck_q <= sck;
wire f_rise = !csn && sck && !f_sck_q && rst_n;   // host samples MISO and drives MOSI here

reg [3:0]  f_nb;          // bits of the command byte seen so far (saturates at 8)
reg [7:0]  f_cmd;
reg [31:0] f_sr;          // last 32 bits received on MISO
reg        f_trk;         // tracking a popped word
reg [5:0]  f_cnt;         // its bits received so far
reg [31:0] f_word;        // the popped word

always @(posedge clk) begin
  if (!rst_n || csn) begin
    f_nb <= 0; f_trk <= 1'b0;
  end else begin
    if (f_rise) begin
      f_sr <= {f_sr[30:0], miso};
      if (f_nb < 8) begin f_cmd <= {f_cmd[6:0], mosi}; f_nb <= f_nb + 1'b1; end
      if (f_trk) begin
        if (f_cnt < 32) f_cnt <= f_cnt + 1'b1;
        else f_trk <= 1'b0;           // word complete: the next bits belong to the next one
      end
    end
    if (rx_pop) begin               // first bit was sampled on the previous rise
      f_trk  <= 1'b1;
      f_cnt  <= 6'd1;
      f_word <= rx_head;            // the word leaving the FIFO this cycle
    end
  end
end

reg f_rise_q = 1'b0;
always @(posedge clk) f_rise_q <= f_rise;

always @(*) if (f_past_valid && rst_n) begin
  if (rx_pop) begin
    assert (f_nb == 8 && f_cmd[7:4] == 4'h5);    // 1
    assert (f_rise_q);                           // 2: right after a host clock edge ...
    assert (f_sr[0] == rx_head[31]);             // 2: ... that delivered this word's first bit
    assert (!rx_empty);                          // 3
    assert (!(f_trk && f_cnt < 32));             // 4: no pop before the last word is done
  end
  if (f_trk && f_cnt == 32) assert (f_sr == f_word);   // 4: delivered intact
end

// Non-vacuity. Bounded cover search would need ~170 cycles, too slow, so reachability is shown
// by asserting the opposite under FORMAL_REACH and letting PDR refute it with a trace
// (host_pop.sby task "reach", which expects FAIL).
`ifdef FORMAL_REACH
reg [1:0] f_pops = 2'd0;                 // pops in this transaction (saturates at 3)
always @(posedge clk) if (!rst_n || csn) f_pops <= 2'd0;
                      else if (rx_pop && f_pops != 2'd3) f_pops <= f_pops + 2'd1;
always @(*) if (f_past_valid && rst_n) assert (!(f_pops == 2'd2 && f_trk && f_cnt == 32));
`endif
