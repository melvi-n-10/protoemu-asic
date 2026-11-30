# AI usage log

The competition asks entrants to describe how AI tools were used. Every meaningful
AI-assisted step is logged here with what was generated and how it was checked.

| Date | Tool | What was generated | How it was verified |
|---|---|---|---|
| 2026-11-30 | Claude | M0 scaffold: filled `info.yaml` (8x4 tiles), placeholder counter in `src/project.v`, cocotb tests in `test/test.py`, WSL setup script | cocotb tests run under Icarus (3/3 pass); Yosys synth reports 24 cells, 0 problems; GitHub `gds`/`test` workflows (pending first push) |
| 2026-12-01 | Claude | M1: `pe_sync.v` (2-flop synchronizer), `uart_tx.v` (8N1 transmitter), top with baud select, cocotb tests with an independent mid-bit-sampling UART receiver model | 4/4 tests pass at 9600/115200/921600/1M baud; mutation check: wrong bit order (2 tests fail) and off-by-one divisor (1 test fails) are both caught; Yosys: 154 cells |
| 2026-12-01 | Claude | M2 draft: `docs/isa.md` (24-bit ISA, 10 opcodes) and `docs/architecture.md` (4 engines, pin map, area budget) | Encodings checked to fit the 14-bit operand field; instruction-memory area estimate checked by synthesizing a 64×24 4-read-port flop memory in Yosys (7 738 cells vs 7 600 estimated); pending human review |
| 2026-12-01 | Claude | M2: ISA v0.2 after review (4 engines × 32 words, 24-bit), `sw/pe_asm.py` assembler + disassembler, 4 example programs, `sw/test_asm.py` | 38 pytest tests: 17 hand-computed encodings from `isa.md`, round trip of all examples and 2 000 random instructions through the disassembler, 14 error cases |
| 2026-12-01 | Claude | M2: cycle-level semantics (`isa.md` §11), `model/pe_model.py` reference model (engine, events, TIME, 2-flop sync, pin crossbar), `model/test_model.py` | 39 model tests against independent references: UART encoder/decoder, SPI loopback, I2C bus generator, USB line encoder (stuffing + NRZI), and published CRC check values (CRC-5/USB, CRC-16/USB, CRC-32, CRC-15/CAN, CRC-8/MAXIM). Tests exposed two firmware/spec issues (sync reset value vs idle-high UART; reset edge on edge-waits), fixed in examples and documented |
