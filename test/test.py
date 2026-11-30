# SPDX-FileCopyrightText: © 2026 Melvin Biju
# SPDX-License-Identifier: Apache-2.0
#
# M4 system tests for the full chip, driven only through its pins: the host SPI
# link (ui[7:5], uo[7]), protocol pins and the IRQ line. Programs come from
# sw/examples and are loaded over SPI exactly as the RP2350 will load them.
# The same tests run as the gate-level test (GATES=yes) on the routed netlist.
#
# Each protocol is checked against an independent model in this file
# (UART encoder/decoder, SPI loopback, I2C bus generator), not against the RTL.

import os
import random
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "sw"))

from pe_asm import assemble  # noqa: E402
from pe_host import GLOBAL, G_CFG, G_EVENTS, G_IRQ, G_IRQ_MASK, R_CLKDIV, R_PINS, R_DBG  # noqa: E402
from pe_host import AsyncProtoEmuHost, ProtoEmuHost, fixed_16_8  # noqa: E402

CLK_NS = 20          # 50 MHz
SPI_HALF = 6         # host SCK half period in clocks (SCK = clk/12)
EX = os.path.join(HERE, "..", "sw", "examples")


def example(name, origin=0):
    return assemble(open(os.path.join(EX, name)).read(), origin=origin)


class Board:
    """Owns ui_in/uio_in so the host SPI driver and protocol stimulus can share them."""

    def __init__(self, dut):
        self.dut = dut
        self.host_bits = 0b100       # cs_n=1, sck=0, mosi=0  (ui[7:5])
        self.lo = 0                  # ui[4:0] = P8..P12 inputs
        self.uio = 0xFF              # P0..P7 inputs (pulled up)
        self._apply()
        self.host = AsyncProtoEmuHost(self.xfer)

    def _apply(self):
        self.dut.ui_in.value = (self.host_bits << 5) | (self.lo & 0x1F)
        self.dut.uio_in.value = self.uio & 0xFF

    def set_in(self, pin, v):
        """Drive logical input pin P0..P12."""
        if pin < 8:
            self.uio = (self.uio & ~(1 << pin)) | (v << pin)
        else:
            self.lo = (self.lo & ~(1 << (pin - 8))) | (v << (pin - 8))
        self._apply()

    def out(self, pin):
        """Read logical output pin P0..P14 (P0-P7 report the pad level incl. open drain)."""
        if pin < 8:
            oe = (int(self.dut.uio_oe.value) >> pin) & 1
            return ((int(self.dut.uio_out.value) >> pin) & 1) if oe else ((self.uio >> pin) & 1)
        return (int(self.dut.uo_out.value) >> (pin - 8)) & 1

    async def xfer(self, data):
        """One SPI mode-0 transaction, MSB first."""
        clk = self.dut.clk
        self.host_bits = 0b000
        self._apply()
        await ClockCycles(clk, SPI_HALF)
        rx = bytearray()
        for byte in data:
            v = 0
            for i in range(7, -1, -1):
                self.host_bits = (byte >> i) & 1             # sck low, mosi = bit
                self._apply()
                await ClockCycles(clk, SPI_HALF)
                v = (v << 1) | ((int(self.dut.uo_out.value) >> 7) & 1)   # sample at rise
                self.host_bits = 0b010 | ((byte >> i) & 1)  # sck high
                self._apply()
                await ClockCycles(clk, SPI_HALF)
            rx.append(v)
        self.host_bits = 0b000
        self._apply()
        await ClockCycles(clk, SPI_HALF)
        self.host_bits = 0b100
        self._apply()
        await ClockCycles(clk, 4)
        return bytes(rx)


async def boot(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    dut.ena.value = 1
    b = Board(dut)
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 5)
    return b


# ----------------------------------------------------------------------------
# independent protocol models
# ----------------------------------------------------------------------------
async def capture(dut, board, pin, cycles):
    trace = []
    for _ in range(cycles):
        await FallingEdge(dut.clk)
        trace.append(board.out(pin))
    return trace


def uart_decode(levels, bit):
    out, t = [], 1
    while t < len(levels) - int(10 * bit):
        if levels[t] == 0 and levels[t - 1] == 1:
            mid = t + bit / 2
            assert levels[int(mid)] == 0, f"glitch at {t}"
            v = sum(levels[int(mid + (i + 1) * bit)] << i for i in range(8))
            assert levels[int(mid + 9 * bit)] == 1, f"framing error at {t}"
            out.append(v)
            t = int(mid + 9 * bit)
        t += 1
    return out


async def drive_uart(dut, board, pin, data, bit, gap_bits=1.0):
    """Drive 8N1 frames on input pin `pin`, bit = cycles per bit (may be fractional)."""
    t = 0.0
    now = 0
    board.set_in(pin, 1)
    for byte in data:
        for v in [0] + [(byte >> i) & 1 for i in range(8)] + [1]:
            t += bit
            board.set_in(pin, v)
            target = int(round(t))
            await ClockCycles(dut.clk, target - now)
            now = target
        t += gap_bits * bit
        target = int(round(t))
        await ClockCycles(dut.clk, target - now)
        now = target


# ----------------------------------------------------------------------------
# tests
# ----------------------------------------------------------------------------
@cocotb.test()
async def test_reset_state(dut):
    """After reset: all uio pins are inputs, outputs idle, MISO low."""
    b = await boot(dut)
    assert int(dut.uio_oe.value) == 0
    assert int(dut.uo_out.value) == 0


@cocotb.test()
async def test_host_id_and_registers(dut):
    """The SPI link works: ID register, and config registers read back what was written."""
    b = await boot(dut)
    h = b.host
    assert await h.read_id() == ProtoEmuHost.ID
    rng = random.Random(4)
    for eng in (0, 1):
        for reg, mask in ((R_CLKDIV, 0xFFFFFF), (R_PINS, 0xFFFFFFFF)):
            v = rng.getrandbits(32) & mask
            await h.write_reg(eng, reg, v)
            assert await h.read_reg(eng, reg) == v
    await h.write_reg(GLOBAL, G_IRQ_MASK, 0xA5)
    assert await h.read_reg(GLOBAL, G_IRQ_MASK) == 0xA5


@cocotb.test()
async def test_uart_tx_and_rx_on_two_engines_at_once(dut):
    """Engine 0 sends UART on P8 while engine 1 receives UART on P9, both at 1 Mbaud.

    Programs are loaded side by side in instruction memory (RX at origin 9)."""
    b = await boot(dut)
    h = b.host
    tx, rx = example("uart_tx.pe"), example("uart_rx.pe", origin=9)
    await h.load(tx.words, 0)
    await h.load(rx.words, rx.origin)
    div = 50e6 / (8 * 1e6)                     # 8 ticks per bit at 1 Mbaud -> 6.25
    await h.configure(0, tx, clkdiv=div, out_base=8, set_base=8)
    await h.configure(1, rx, clkdiv=div, in_base=9, jmp_pin=9)
    b.set_in(9, 1)                             # RX line idle
    await h.start(1, rx.origin)
    await h.start(0, tx.origin)

    rng = random.Random(9)
    tx_data = [0x55, 0x00, 0xFF, 0xA3]
    rx_data = [0x0F, 0xF0] + [rng.randrange(256) for _ in range(2)]
    cap = cocotb.start_soon(capture(dut, b, 8, 4 * 10 * 50 + 3000))   # TX starts mid-push
    rx_task = cocotb.start_soon(drive_uart(dut, b, 9, rx_data, 50 * 1.02))  # 2 % slow sender
    await h.push(0, tx_data)                   # fits the 4-deep TX FIFO
    trace = await cap
    await rx_task
    assert uart_decode(trace, 50) == tx_data
    st = await h.status()
    assert st["rx"][1] == len(rx_data), st
    got = [v >> 24 for v in await h.pop(1, len(rx_data))]
    assert got == rx_data
    assert (await h.status())["events"] == 0   # no framing error


@cocotb.test()
async def test_uart_tx_115200(dut):
    """A real baud rate: 115200 from 50 MHz with the fractional divider (54.25 cycles/tick)."""
    b = await boot(dut)
    h = b.host
    tx = example("uart_tx.pe")
    await h.load(tx.words)
    await h.configure(0, tx, clkdiv=50e6 / (8 * 115200), out_base=8, set_base=8)
    await h.start(0)
    cap = cocotb.start_soon(capture(dut, b, 8, 2 * 10 * 434 + 2500))
    await h.push(0, [0x4A, 0x53])              # "JS"
    trace = await cap
    assert uart_decode(trace, 50e6 / 115200) == [0x4A, 0x53]


@cocotb.test()
async def test_spi_controller_loopback(dut):
    """SPI mode 0 controller on engine 0: SCK=P10, MOSI=P11, MISO=P12 wired to MOSI."""
    b = await boot(dut)
    h = b.host
    p = example("spi_mode0.pe")
    await h.load(p.words)
    await h.configure(0, p, clkdiv=4, side_base=10, out_base=11, in_base=12,
                      out_shift_right=False, in_shift_right=False,
                      autopull=True, pull_thresh=8, autopush=True, push_thresh=8)
    data = [0xA5, 0x3C, 0x81, 0x7E]
    await h.push(0, [d << 24 for d in data])

    async def loopback():
        while True:
            await FallingEdge(dut.clk)
            b.set_in(12, b.out(11))
    lb = cocotb.start_soon(loopback())
    await h.start(0)
    sck = await capture(dut, b, 10, 4 * 8 * 16 + 200)
    lb.cancel()
    assert sum(1 for a, c in zip(sck, sck[1:]) if a == 0 and c == 1) == 32
    got = [v & 0xFF for v in await h.pop(0, 4)]
    assert got == data


@cocotb.test()
async def test_open_drain_pin(dut):
    """Open-drain P0 never drives high: oe follows the inverted value, output stays 0."""
    b = await boot(dut)
    h = b.host
    p = assemble("set pindirs, 1\n.wrap_target\nset pins, 0 [3]\nset pins, 1 [3]\n.wrap")
    await h.load(p.words)
    await h.configure(0, p, set_base=0)
    await h.set_pins(owner_e1=0, open_drain=0b1)
    await h.start(0)
    seen = set()
    for _ in range(40):
        await FallingEdge(dut.clk)
        oe, out = int(dut.uio_oe.value) & 1, int(dut.uio_out.value) & 1
        assert out == 0
        seen.add(oe)
    assert seen == {0, 1}                      # actively pulls low, releases for high


@cocotb.test()
async def test_i2c_monitor_events_and_irq_pin(dut):
    """Engine 1 watches SDA=P0 / SCL=P1 (driven by an I2C bus model) and raises
    START/STOP events; the host sees them as IRQ bits and on the P14 IRQ line."""
    b = await boot(dut)
    h = b.host
    p = example("i2c_monitor.pe", origin=4)
    await h.load(p.words, p.origin)
    await h.configure(1, p, in_base=0, jmp_pin=0)
    await h.write_reg(GLOBAL, G_IRQ_MASK, 0b110)
    await h.write_reg(GLOBAL, G_CFG, 1)        # IRQ on P14 (uo[6])
    await h.start(1, p.origin)
    assert b.out(14) == 0

    async def bus(seq, hold=40):
        for sda, scl in seq:
            b.set_in(0, sda)
            b.set_in(1, scl)
            await ClockCycles(dut.clk, hold)
    await bus([(1, 1), (0, 1), (0, 0)])        # START
    assert (await h.read_reg(GLOBAL, G_IRQ)) & 0b110 == 0b010
    assert b.out(14) == 1
    for bit in [1, 0, 1, 1, 0, 0, 1, 0]:       # a data byte, incl. 1s while SCL high
        await bus([(bit, 0), (bit, 1), (bit, 0)])
    assert (await h.read_reg(GLOBAL, G_IRQ)) & 0b100 == 0     # no false STOP
    await bus([(0, 0), (0, 1), (1, 1)])        # STOP
    assert (await h.read_reg(GLOBAL, G_IRQ)) & 0b110 == 0b110
    await h.write_reg(GLOBAL, G_IRQ, 0xFF)     # clear
    await h.write_reg(GLOBAL, G_EVENTS, 0xFF << 8)
    await ClockCycles(dut.clk, 2)
    assert (await h.read_reg(GLOBAL, G_IRQ)) == 0
    assert b.out(14) == 0


@cocotb.test()
async def test_restart_and_debug_pc(dut):
    """Host restart puts the engine at start_pc; the debug register reports the PC."""
    b = await boot(dut)
    h = b.host
    p = assemble("loop:\n    wait 1 gpio 15\n", origin=20)   # P15 always reads 0: parks here
    await h.load(p.words, p.origin)
    await h.configure(0, p)
    await h.start(0, 20)
    await ClockCycles(dut.clk, 10)
    assert (await h.read_reg(0, R_DBG)) & 31 == 20


@cocotb.test()
async def test_rx_pop_one_word_per_transaction_loses_nothing(dut):
    """Popping one word per SPI transaction must not drop the word after it."""
    b = await boot(dut)
    h = b.host
    p = assemble("""
        set x, 11
        mov isr, x
        push
        set x, 22
        mov isr, x
        push
        set x, 33
        mov isr, x
        push
    park:
        wait 1 gpio 15
    """)
    await h.load(p.words)
    await h.configure(0, p)
    await h.start(0)
    await ClockCycles(dut.clk, 20)
    got = [(await h.pop(0, 1))[0] for _ in range(3)]
    assert got == [11, 22, 33]
    assert (await h.status())["rx"][0] == 0
