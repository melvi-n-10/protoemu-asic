# SPDX-FileCopyrightText: © 2026 Melvin Biju
# SPDX-License-Identifier: Apache-2.0
"""pytest entry point: builds the harness with Icarus and runs the differential test."""
import os

from cocotb_tools.runner import get_runner

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "..", "src")


def test_engine_diff():
    runner = get_runner(os.environ.get("SIM", "icarus"))
    runner.build(
        sources=[os.path.join(HERE, "pe_engine_tb.v")]
        + [os.path.join(SRC, f) for f in ("pe_engine.v", "pe_fifo.v", "pe_events.v")],
        hdl_toplevel="pe_engine_tb",
        build_dir=os.path.join(HERE, "sim_build"),
        always=True,
    )
    runner.test(hdl_toplevel="pe_engine_tb", test_module="test_engine_diff",
                test_dir=HERE, build_dir=os.path.join(HERE, "sim_build"))
