# AI usage log

The competition asks entrants to describe how AI tools were used. Every meaningful
AI-assisted step is logged here with what was generated and how it was checked.

| Date | Tool | What was generated | How it was verified |
|---|---|---|---|
| 2026-11-30 | Claude | M0 scaffold: filled `info.yaml` (8x4 tiles), placeholder counter in `src/project.v`, cocotb tests in `test/test.py`, WSL setup script | cocotb tests run under Icarus (3/3 pass); Yosys synth reports 24 cells, 0 problems; GitHub `gds`/`test` workflows (pending first push) |
| 2026-12-01 | Claude | M1: `pe_sync.v` (2-flop synchronizer), `uart_tx.v` (8N1 transmitter), top with baud select, cocotb tests with an independent mid-bit-sampling UART receiver model | 4/4 tests pass at 9600/115200/921600/1M baud; mutation check: wrong bit order (2 tests fail) and off-by-one divisor (1 test fails) are both caught; Yosys: 154 cells |
