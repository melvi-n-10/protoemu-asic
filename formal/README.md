# Formal verification

Proofs with [SymbiYosys](https://github.com/YosysHQ/sby) over the real RTL in `src/`.
Run them all with `bash formal/run_all.sh` (about 90 seconds).

| Job | What is proved | Method | Result |
|---|---|---|---|
| `fifo.sby` | `pe_fifo`: count never exceeds the depth; empty, full and level agree with it; a refused push or pop changes nothing; every word comes out exactly once, in order, unchanged | k-induction (depth 8) + cover | proved, covers reached |
| `events.sby` | `pe_events`: a set or pulse wins over a clear in the same cycle; a clear without set clears; a pulse lasts exactly one cycle; untouched flags hold; IRQ bits latch until the host clears them | k-induction (depth 8) + cover | proved, covers reached |
| `core_pins.sby` | `pe_core` with both engines: an open-drain pin never drives high; a push-pull pin follows only its owner engine; an open-drain pin pulls low exactly when its owner outputs 0 | 1-step induction over every state of the core | proved |
| `host_pop.sby` | `pe_host` RX pop, from the host's side of SPI: only a pop command pops; a word is popped only right after the host clocked its first bit, so a transaction that ends earlier loses nothing; an empty FIFO is never popped; the 32 bits the host receives are exactly the popped word; the next word is not popped early | unbounded proof with ABC's PDR engine; reachability of two whole words in a row shown by a PDR trace (161 cycles) | proved, reachable |

## How the properties are attached

Each property file (`*_props.vh`) is included at the end of its module, only when `FORMAL` is
defined:

```verilog
`ifdef FORMAL
`include "pe_fifo_props.vh"
`endif
```

This gives the properties access to internal registers, which k-induction needs. SystemVerilog
`bind` would keep the RTL files untouched, but open-source Yosys does not support it: Yosys
0.33 silently ignores a `bind` (a deliberately false property still "passed"), and Yosys 0.71
rejects it. Synthesis, simulation and the Tiny Tapeout flow never define `FORMAL`. To confirm
the hooks change nothing, the whole chip was synthesized with Yosys from the original and the
hooked sources: the two netlists are byte-for-byte identical (same MD5).

## Checking that the proofs can fail

A proof that cannot fail proves nothing, so every job was run against deliberately broken RTL:

| Planted bug | Caught by |
|---|---|
| FIFO accepts a push when full (overwrites the oldest word) | `fifo`: pointer/count invariant, real trace in the base case |
| FIFO pop does not advance the read pointer | `fifo`: pointer/count invariant |
| Event clear wins over a set in the same cycle | `events` |
| Event pulse never ends | `events`: real trace at step 4 |
| Open-drain mode ignored (pin drives high) | `core_pins` |
| Host pops a word when it is loaded, before its first bit is sent (the original lossy-pop design) | `host_pop`: "the bit just received is the popped word's MSB" |
| Host keeps a peeked word across a chip-select high | `host_pop`: "only a pop command pops" |

One planted bug did **not** fail `core_pins`: driving the raw value on an open-drain pin's
output while leaving its output enable correct. The pad still never drives high, because the
enable already requires the value to be 0, so that change is not visible on the pins.

## What the proofs found

* **Reset in the middle of an SPI transaction.** If reset is released while the host holds
  CS_N low with SCK high, the host interface's edge detector (reset to "SCK low") sees a
  phantom rising edge, and every later bit is shifted by one. The demo board resets the
  project before talking to it, so this does not happen in practice; `host_pop` states it as an
  assumption (CS_N is high during reset) and `docs/host_interface.md` documents it.
* **Mistakes in the properties themselves.** An operator-precedence error (`a & b == 0` parses
  as `a & (b == 0)`), a tracker that kept comparing after a word was complete, and a cover
  that fired one word too early were all found when results did not match expectations, and
  fixed. They are listed because "the proof passes" is only as good as what it states.

## Scope

Assumptions are explicit at the top of each property file. `host_pop` lets SCK toggle as fast
as every clock, which is more general than the real clk/10 limit (that limit comes from the
input synchronizers, outside `pe_host`). The engines themselves are verified against the
reference model by the differential test (`test/engine/`), not by formal proof: the engine's
state is large and its behaviour is specified by the model rather than by a short list of
properties.
