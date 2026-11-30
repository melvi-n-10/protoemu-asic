# AI usage log

The competition asks entrants to describe how AI tools were used. Every meaningful
AI-assisted step is logged here with what was generated and how it was checked.

| Date | Tool | What was generated | How it was verified |
|---|---|---|---|
| 2026-11-30 | Claude | M0 scaffold: filled `info.yaml` (8x4 tiles), placeholder counter in `src/project.v`, cocotb tests in `test/test.py`, WSL setup script | cocotb tests run under Icarus (3/3 pass); Yosys synth reports 24 cells, 0 problems; GitHub `gds`/`test` workflows (pending first push) |
