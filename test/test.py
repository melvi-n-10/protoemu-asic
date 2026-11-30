# SPDX-FileCopyrightText: © 2026 Melvin Biju
# SPDX-License-Identifier: Apache-2.0
#
# M1 tests: fixed UART transmitter, checked against an independent UART
# receiver model that knows nothing about the RTL (it samples the TX pin at
# the middle of each bit using the *nominal* baud rate, like a real receiver).
# These run as the RTL test and as the gate-level test (GATES=yes), so they
# only use top-level pins.

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, Timer

CLK_PERIOD_NS = 20  # 50 MHz, matches clock_hz in info.yaml
BAUDS = {0: 115200, 1: 9600, 2: 1_000_000, 3: 921600}  # ui_in[2:1] -> baud


def tx_bit(dut):
    return int(dut.uo_out.value) & 1


def busy_bit(dut):
    return (int(dut.uo_out.value) >> 1) & 1


async def reset(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 5)


class UartRx:
    """Independent 8N1 receiver model watching uo_out[0]."""

    def __init__(self, dut, baud):
        self.dut = dut
        self.bit_ps = round(1e12 / baud)
        self.bytes = []
        self.errors = []

    async def run(self):
        while True:
            # wait for the falling edge of the start bit
            while tx_bit(self.dut) == 1:
                await self.dut.uo_out.value_change
            await Timer(self.bit_ps // 2, unit="ps")  # middle of start bit
            if tx_bit(self.dut) != 0:
                self.errors.append("glitch: start bit not low at mid-bit")
                continue
            value = 0
            for i in range(8):
                await Timer(self.bit_ps, unit="ps")
                value |= tx_bit(self.dut) << i
            await Timer(self.bit_ps, unit="ps")
            if tx_bit(self.dut) != 1:
                self.errors.append(f"framing error after byte 0x{value:02x}")
            self.bytes.append(value)


async def pulse_start(dut, baud_sel, byte):
    dut.uio_in.value = byte
    dut.ui_in.value = (baud_sel << 1) | 1
    await ClockCycles(dut.clk, 4)
    dut.ui_in.value = baud_sel << 1
    await ClockCycles(dut.clk, 4)


async def wait_idle(dut):
    while busy_bit(dut):
        await FallingEdge(dut.clk)


@cocotb.test()
async def test_idle_after_reset(dut):
    """TX idles high, BUSY low, uio pins are all inputs, unused outputs 0."""
    await reset(dut)
    assert tx_bit(dut) == 1
    assert busy_bit(dut) == 0
    assert int(dut.uio_oe.value) == 0
    assert int(dut.uo_out.value) >> 2 == 0


@cocotb.test()
async def test_all_bauds_random_bytes(dut):
    """Corner and random bytes at every baud rate arrive intact."""
    await reset(dut)
    rng = random.Random(2026)
    for sel, baud in BAUDS.items():
        n = 3 if baud == 9600 else 16  # 9600 is slow to simulate
        data = [0x00, 0xFF, 0x55, 0xAA][: min(n, 4)]
        data += [rng.randrange(256) for _ in range(n - len(data))]
        rx = UartRx(dut, baud)
        task = cocotb.start_soon(rx.run())
        for b in data:
            await pulse_start(dut, sel, b)
            await wait_idle(dut)
        await Timer(2 * rx.bit_ps, unit="ps")
        task.cancel()
        assert not rx.errors, f"{baud} baud: {rx.errors}"
        assert rx.bytes == data, f"{baud} baud: sent {data}, got {rx.bytes}"
        dut._log.info(f"{baud} baud: {len(data)} bytes OK")


@cocotb.test()
async def test_start_while_busy_ignored(dut):
    """A second START during a frame must not corrupt it or add a frame."""
    await reset(dut)
    sel = 2  # 1 Mbaud = 50 cycles/bit
    rx = UartRx(dut, BAUDS[sel])
    task = cocotb.start_soon(rx.run())
    await pulse_start(dut, sel, 0x3C)
    await ClockCycles(dut.clk, 150)          # mid-frame
    await pulse_start(dut, sel, 0xC3)        # different data, second edge
    await wait_idle(dut)
    await Timer(30 * rx.bit_ps, unit="ps")
    task.cancel()
    assert rx.bytes == [0x3C], f"got {[hex(b) for b in rx.bytes]}"
    assert not rx.errors, rx.errors


@cocotb.test()
async def test_bit_timing(dut):
    """Start bit lasts exactly the divisor (50 cycles at 1 Mbaud)."""
    await reset(dut)
    sel = 2
    dut.uio_in.value = 0xFF  # start bit followed by 1s: one clean low pulse
    dut.ui_in.value = (sel << 1) | 1
    while tx_bit(dut) == 1:
        await FallingEdge(dut.clk)
    low = 0
    while tx_bit(dut) == 0:
        await FallingEdge(dut.clk)
        low += 1
    assert low == 50, f"start bit lasted {low} cycles, expected 50"
