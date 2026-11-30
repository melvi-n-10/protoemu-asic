# SPDX-FileCopyrightText: © 2026 Melvin Biju
# SPDX-License-Identifier: Apache-2.0
#
# M0 tests for the placeholder counter. These also run as the gate-level
# test (GATES=yes) on GitHub, so they only touch top-level pins.

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

CLK_PERIOD_NS = 20  # 50 MHz, matches clock_hz in info.yaml


async def reset(dut):
    clock = Clock(dut.clk, CLK_PERIOD_NS, unit="ns")
    cocotb.start_soon(clock.start())
    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)  # sample away from the active edge


@cocotb.test()
async def test_reset_state(dut):
    """After reset every output is known and zero; uio pins are inputs."""
    await reset(dut)
    assert int(dut.uo_out.value) == 0
    assert int(dut.uio_out.value) == 0
    assert int(dut.uio_oe.value) == 0


@cocotb.test()
async def test_count_and_hold(dut):
    """Counter advances only while ui_in[0]=1 and wraps at 256."""
    await reset(dut)
    expected = 0
    rng = random.Random(1234)
    for _ in range(600):
        en = rng.randint(0, 1)
        dut.ui_in.value = en | (rng.randint(0, 127) << 1)  # upper bits must be ignored
        await FallingEdge(dut.clk)
        if en:
            expected = (expected + 1) & 0xFF
        assert int(dut.uo_out.value) == expected, (
            f"uo_out={int(dut.uo_out.value)} expected={expected}"
        )


@cocotb.test()
async def test_reset_mid_count(dut):
    """Asserting rst_n mid-run returns the counter to zero."""
    await reset(dut)
    dut.ui_in.value = 1
    await ClockCycles(dut.clk, 37)
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 2)
    await FallingEdge(dut.clk)
    assert int(dut.uo_out.value) == 0
