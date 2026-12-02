# SPDX-FileCopyrightText: © 2026 Melvin Biju
# SPDX-License-Identifier: Apache-2.0
"""Cycle-accurate Python reference model of ProtoEmu (ISA v0.2, docs/isa.md section 11).

The RTL is checked against this model cycle by cycle, so the model favours being
obviously correct over being fast. One call to `System.step()` is one system clock.

    sys = System()
    sys.load(0, prog.words)                    # program into instruction memory at 0
    e = sys.engines[0]
    e.cfg.clkdiv = 8 << 8; e.enable()
    for _ in range(1000):
        sys.step(pins_in)                      # pins_in: 16-bit pad input value
        out = sys.pins_out                     # 16-bit pad output value
"""

from collections import deque
from dataclasses import dataclass

MASK32 = 0xFFFFFFFF
IMEM_WORDS = 32
NPINS = 16
N_ENGINES = 2   # docs/isa.md decision 4 (area); events/pins keep room for 4
FIFO_DEPTH = 4


def _bitrev32(v):
    return int(f"{v & MASK32:032b}"[::-1], 2)


def _sext10(v):
    return v - 0x400 if v & 0x200 else v


def _mask(n):
    return (1 << n) - 1 if n < 32 else MASK32


def _rotr16(v, n):
    n %= NPINS
    return ((v >> n) | (v << (NPINS - n))) & 0xFFFF


@dataclass
class EngineConfig:
    clkdiv: int = 0x100            # 16.8 fixed point, ticks every clkdiv/256 cycles
    wrap_bottom: int = 0
    wrap_top: int = IMEM_WORDS - 1
    jmp_pin: int = 0
    side_count: int = 0
    in_shift_right: bool = True
    out_shift_right: bool = True
    autopush: bool = False
    push_thresh: int = 32          # 1..32
    autopull: bool = False
    pull_thresh: int = 32          # 1..32
    in_base: int = 0
    out_base: int = 0
    out_count: int = 1             # 0..16
    set_base: int = 0
    set_count: int = 1             # 0..8
    side_base: int = 0
    nrzi_tx: bool = False
    nrzi_rx: bool = False
    nrzi_toggle_on_one: bool = False   # False: USB convention (0 toggles)
    out_diff: bool = False             # OUT/MOV PINS drive OUT_BASE+1 = ~(coded bit 0)
    stuff_len: int = 0                 # 0 = off
    stuff_same: bool = False           # False: count ones, True: count identical bits
    stuff_path_rx: bool = False
    destuff: bool = False
    crc_poly: int = 0
    crc_width: int = 16
    crc_reflect: bool = False
    crc_seed: int = 0
    crc_feed_out: bool = False
    crc_feed_in: bool = False
    timeout: int = 0                   # ticks, 0 = never
    sync_load: int = 0                 # 16.8 value loaded into acc on WAIT ... sync


class Events:
    """8 shared event flags with registered (next-cycle) updates."""

    def __init__(self):
        self.flags = 0
        self.irq = 0
        self._set = self._clr = self._pulse = self._prev_pulse = 0

    def set(self, n, irq=False):
        self._set |= 1 << n
        if irq:
            self.irq |= 1 << n

    def pulse(self, n, irq=False):
        self._pulse |= 1 << n
        if irq:
            self.irq |= 1 << n

    def clear(self, n):
        self._clr |= 1 << n

    def commit(self):
        f = (self.flags & ~self._clr & ~self._prev_pulse) | self._set | self._pulse
        self.flags = f & 0xFF
        self._prev_pulse = self._pulse & ~self._set
        self._set = self._clr = self._pulse = 0


class Engine:
    def __init__(self, idx, imem, events):
        self.idx, self.imem, self.ev = idx, imem, events
        self.cfg = EngineConfig()
        self.tx_fifo, self.rx_fifo = deque(), deque()
        self.hook = None   # optional callback(engine, word, done, tick, info) for coverage
        self.reset()

    # ---- host-side controls ---------------------------------------------
    def reset(self):
        self.enabled = False
        self.pc = 0
        self.x = self.y = 0
        self.isr = self.osr = 0
        self.isr_count = 0
        self.osr_count = 32          # OSR starts empty
        self.z = self.to = 0
        self.acc = 0
        self.dly = 0
        self.wait_ticks = 0
        self.waiting = False
        self.crc = 0
        self.crc_on = False
        self.run = 0
        self.run_last = 0
        self.nrzi_tx_level = 1
        self.nrzi_rx_prev = 1
        self.out_val = 0
        self.out_en = 0
        self.prev_pins = 0
        self.tx_fifo.clear()
        self.rx_fifo.clear()

    def enable(self, on=True):
        self.enabled = on
        self.acc = 0

    def restart(self, start_pc=0, pins=None):
        """Host restart: control state only (matches pe_engine `restart`)."""
        self.pc, self.dly, self.acc, self.waiting = start_pc, 0, 0, False
        if pins is not None:
            self.prev_pins = pins

    tx_depth = FIFO_DEPTH   # FIFO join was dropped for area (docs/isa.md decision 5)
    rx_depth = FIFO_DEPTH

    def host_push(self, v):
        """Host writes TX FIFO. Returns False if full."""
        if len(self.tx_fifo) >= self.tx_depth:
            return False
        self.tx_fifo.append(v & MASK32)
        return True

    def host_pop(self):
        """Host reads RX FIFO. Returns None if empty."""
        return self.rx_fifo.popleft() if self.rx_fifo else None

    # ---- helpers -----------------------------------------------------------
    def _pins_rel(self, pins):
        return _rotr16(pins, self.cfg.in_base)

    def _write_pins(self, base, count, value):
        for i in range(count):
            p = (base + i) % NPINS
            self.out_val = (self.out_val & ~(1 << p)) | (((value >> i) & 1) << p)

    def _write_dirs(self, base, count, value):
        for i in range(count):
            p = (base + i) % NPINS
            self.out_en = (self.out_en & ~(1 << p)) | (((value >> i) & 1) << p)

    def _run_update(self, b):
        if self.cfg.stuff_same:
            self.run = min(self.run + 1, 15) if (b == self.run_last and self.run) else 1
        else:
            self.run = min(self.run + 1, 15) if b else 0
        self.run_last = b

    def _stuff_due(self):
        return self.cfg.stuff_len != 0 and self.run >= self.cfg.stuff_len

    def _crc_feed(self, b):
        c = self.cfg
        w = c.crc_width
        m = _mask(w)
        if c.crc_reflect:
            fb = b ^ (self.crc & 1)
            self.crc = (self.crc >> 1) ^ (c.crc_poly if fb else 0)
        else:
            fb = b ^ ((self.crc >> (w - 1)) & 1)
            self.crc = ((self.crc << 1) & m) ^ (c.crc_poly if fb else 0)
        self.crc &= m

    def _out_pins(self, value):
        """OUT PINS / MOV PINS: bit 0 through run counter and NRZI coder."""
        c = self.cfg
        b0 = value & 1
        if c.stuff_len and not c.stuff_path_rx:
            self._run_update(b0)
        if c.nrzi_tx:
            toggle = b0 if c.nrzi_toggle_on_one else (b0 ^ 1)
            self.nrzi_tx_level ^= toggle
            value = (value & ~1) | self.nrzi_tx_level
        if c.out_diff:                     # differential pair (USB D+/D-)
            value = (value & ~2) | ((value & 1) ^ 1) << 1
        self._write_pins(c.out_base, c.out_count, value)

    def _status(self):
        return (self.ev.flags | (len(self.tx_fifo) << 8) | (len(self.rx_fifo) << 12)
                | (self.z << 16) | (self.to << 17) | (self.isr_count << 18))

    def _jmp_cond(self, cond, arg, pins):
        c = self.cfg
        if cond == 0:
            return True
        if cond == 1:
            return self.x == 0
        if cond == 2:
            t = self.x != 0
            self.x = (self.x - 1) & MASK32
            return t
        if cond == 3:
            return self.y == 0
        if cond == 4:
            t = self.y != 0
            self.y = (self.y - 1) & MASK32
            return t
        if cond == 5:
            return self.x != self.y
        if cond in (6, 7):
            v = (pins >> c.jmp_pin) & 1
            return v == 1 if cond == 6 else v == 0
        if cond == 8:
            return self.osr_count < c.pull_thresh
        if cond == 9:
            return len(self.rx_fifo) > 0
        if cond == 10:
            return self.z == 1
        if cond == 11:
            return self.z == 0
        if cond == 12:
            if (self.ev.flags >> arg) & 1:
                self.ev.clear(arg)
                return True
            return False
        if cond == 13:
            return self.to == 1
        if cond == 14:
            return self._stuff_due()
        if cond == 15:
            return len(self.tx_fifo) == 0
        raise AssertionError(cond)

    def _wait_cond(self, src, arg, pol, pins):
        if src == 0:
            return ((pins >> (arg & 15)) & 1) == pol
        if src == 1:
            return ((self._pins_rel(pins) >> (arg & 15)) & 1) == pol
        if src == 2:
            return ((self.ev.flags >> (arg & 7)) & 1) == pol
        if src == 3:
            p = (self.cfg.in_base + (arg & 15)) % NPINS
            now, before = (pins >> p) & 1, (self.prev_pins >> p) & 1
            return now == pol and before != pol
        if src == 4:
            mask, match = arg >> 4, arg & 15
            return ((self._pins_rel(pins) & mask) == match) == bool(pol)
        return False  # reserved sources never complete

    # ---- one system clock ----------------------------------------------
    def step(self, pins, time):
        """pins: synchronized 16-bit pin input. time: global TIME counter."""
        if not self.enabled:
            self.prev_pins = pins
            return
        c = self.cfg
        acc = self.acc + 0x100
        div = max(c.clkdiv, 0x100)
        tick = acc >= div
        if tick:
            acc -= div
        self.acc = acc

        if self.dly:
            if tick:
                self.dly -= 1
            self.prev_pins = pins
            return

        word = self.imem[self.pc]
        op = (word >> 20) & 0xF
        if tick or (op == 1 and self.waiting):   # isa.md 11.3: stalled WAITs poll every cycle
            self._evaluate(word, op, tick, pins, time)
        self.prev_pins = pins

    def _evaluate(self, word, op, tick, pins, time):
        c = self.cfg
        ds = (word >> 14) & 0x3F
        o = word & 0x3FFF
        delay_bits = 6 - c.side_count
        delay = ds & ((1 << delay_bits) - 1)

        done, jump_to = True, None

        if op == 0:  # JMP
            cond, arg, addr = o >> 10, (o >> 6) & 15, o & 31
            if self._jmp_cond(cond, arg, pins):
                jump_to = addr

        elif op == 1:  # WAIT
            pol, src = (o >> 13) & 1, (o >> 10) & 7
            use_to, sync, arg = (o >> 9) & 1, (o >> 8) & 1, o & 0xFF
            if not self.waiting:
                self.waiting, self.wait_ticks = True, 0
            if self._wait_cond(src, arg, pol, pins):
                self.to = 0
                if src == 2 and pol == 1:
                    self.ev.clear(arg & 7)
            elif use_to and c.timeout and tick and self.wait_ticks + 1 >= c.timeout:
                self.to = 1
            else:
                done = False
                if tick:
                    self.wait_ticks += 1
            if done:
                self.waiting = False
                if sync:
                    self.acc = c.sync_load

        elif op == 2:  # IN
            src, n = (o >> 11) & 7, (o & 31) or 32
            if c.autopush and self.isr_count + n >= c.push_thresh and \
                    len(self.rx_fifo) >= self.rx_depth:
                done = False
            else:
                drop = False
                if src == 0:
                    data = self._pins_rel(pins)
                    b0 = data & 1
                    if c.nrzi_rx:
                        same = b0 == self.nrzi_rx_prev
                        self.nrzi_rx_prev = b0
                        b0 = (0 if same else 1) if c.nrzi_toggle_on_one else (1 if same else 0)
                        data = (data & ~1) | b0
                    if c.stuff_len and c.stuff_path_rx:
                        drop = c.destuff and self._stuff_due()
                        self._run_update(b0)
                    if n == 1 and self.crc_on and c.crc_feed_in and not drop:
                        self._crc_feed(b0)
                else:
                    data = {1: self.x, 2: self.y, 3: 0, 4: self.isr, 5: self.osr}.get(src, 0)
                if not drop:
                    data &= _mask(n)
                    if c.in_shift_right:
                        self.isr = ((self.isr >> n) | (data << (32 - n))) & MASK32 if n < 32 else data
                    else:
                        self.isr = ((self.isr << n) | data) & MASK32 if n < 32 else data
                    self.isr_count = min(self.isr_count + n, 32)
                    if c.autopush and self.isr_count >= c.push_thresh:
                        self.rx_fifo.append(self.isr)
                        self.isr, self.isr_count = 0, 0

        elif op == 3:  # OUT
            dst, n = (o >> 11) & 7, (o & 31) or 32
            if c.autopull and self.osr_count >= c.pull_thresh:
                if not self.tx_fifo:
                    done = False
                else:
                    self.osr, self.osr_count = self.tx_fifo.popleft(), 0
            if done:
                if c.out_shift_right:
                    data = self.osr & _mask(n)
                    self.osr = (self.osr >> n) if n < 32 else 0
                else:
                    data = (self.osr >> (32 - n)) & _mask(n)
                    self.osr = (self.osr << n) & MASK32 if n < 32 else 0
                self.osr_count = min(self.osr_count + n, 32)
                if dst == 0:
                    if n == 1 and self.crc_on and c.crc_feed_out:
                        self._crc_feed(data & 1)
                    self._out_pins(data)
                elif dst == 1:
                    self.x = data
                elif dst == 2:
                    self.y = data
                elif dst == 4:
                    self._write_dirs(c.out_base, c.out_count, data)
                elif dst == 5:
                    jump_to = data & 31
                elif dst == 6:
                    self.isr, self.isr_count = data, n
                # dst 7: reserved (was EXEC, removed: isa.md decision 6) -> NULL

        elif op == 4:  # PUSH / PULL
            pull, ifc, block = (o >> 13) & 1, (o >> 12) & 1, (o >> 11) & 1
            if pull:
                if ifc and self.osr_count < c.pull_thresh:
                    pass
                elif self.tx_fifo:
                    self.osr, self.osr_count = self.tx_fifo.popleft(), 0
                elif block:
                    done = False
                else:
                    self.osr, self.osr_count = self.x, 0
            else:
                if ifc and self.isr_count < c.push_thresh:
                    pass
                elif len(self.rx_fifo) < self.rx_depth:
                    self.rx_fifo.append(self.isr)
                    self.isr, self.isr_count = 0, 0
                elif block:
                    done = False
                else:
                    self.isr, self.isr_count = 0, 0

        elif op == 5:  # MOV
            dst, mop, src = (o >> 11) & 7, (o >> 9) & 3, (o >> 5) & 15
            v = {0: self._pins_rel(pins), 1: self.x, 2: self.y, 3: 0, 4: self._status(),
                 5: self.isr, 6: self.osr, 7: self.crc, 8: time & MASK32}.get(src, 0)
            if mop == 1:
                v = ~v & MASK32
            elif mop == 2:
                v = _bitrev32(v)
            if dst == 0:
                self._out_pins(v)
            elif dst == 1:
                self.x = v
            elif dst == 2:
                self.y = v
            elif dst == 3:
                self._write_dirs(c.out_base, c.out_count, v)
            # dst 4: reserved (was EXEC, removed: isa.md decision 6)
            elif dst == 5:
                jump_to = v & 31
            elif dst == 6:
                self.isr, self.isr_count = v, 0
            elif dst == 7:
                self.osr, self.osr_count = v, 0

        elif op == 6:  # SET
            dst, imm = (o >> 11) & 7, o & 0xFF
            if dst == 0:
                self._write_pins(c.set_base, c.set_count, imm)
                if c.nrzi_tx and c.set_base == c.out_base:
                    self.nrzi_tx_level = imm & 1
            elif dst == 1:
                self.x = imm
            elif dst == 2:
                self.y = imm
            elif dst == 3:
                self._write_dirs(c.set_base, c.set_count, imm)

        elif op == 7:  # ALU
            use_y, aop, imm = (o >> 13) & 1, (o >> 10) & 7, o & 0x3FF
            r = self.y if use_y else self.x
            if aop == 0:
                r = (r + _sext10(imm)) & MASK32
                self.z = int(r == 0)
            elif aop == 1:
                self.z = int(r == (_sext10(imm) & MASK32))
            elif aop == 2:
                self.z = int(r < imm)
            elif aop == 3:
                r &= imm
                self.z = int(r == 0)
            if aop in (0, 3):
                if use_y:
                    self.y = r
                else:
                    self.x = r

        elif op == 8:  # EVT
            eop, irq, n = (o >> 12) & 3, (o >> 3) & 1, o & 7
            if eop == 0:
                self.ev.set(n, bool(irq))
            elif eop == 1:
                self.ev.clear(n)
            elif eop == 2:
                self.ev.pulse(n, bool(irq))

        elif op == 9:  # CRC
            cop = (o >> 12) & 3
            if cop == 0:
                self.crc = c.crc_seed & _mask(c.crc_width)
            elif cop == 1:
                self.crc_on = True
            elif cop == 2:
                self.crc_on = False
        # opcodes 10-15: NOP

        # side-set: applied whenever evaluated, wins over the instruction's own pin writes
        if c.side_count:
            self._write_pins(c.side_base, c.side_count, ds >> delay_bits)

        if self.hook:
            self.hook(self, word, done, tick, locals())
        if not done:
            return
        if jump_to is not None:
            self.pc = jump_to
        else:
            self.pc = c.wrap_bottom if self.pc == c.wrap_top else (self.pc + 1) % IMEM_WORDS
        self.dly = delay


class System:
    """Shared instruction memory, 4 engines, events, TIME, pin sync and crossbar."""

    def __init__(self, n_engines=N_ENGINES):
        self.imem = [0] * IMEM_WORDS
        self.events = Events()
        self.engines = [Engine(i, self.imem, self.events) for i in range(n_engines)]
        self.time = 0
        self.sync1 = self.sync2 = 0      # 2-flop input synchronizer
        self.owner = [0] * NPINS         # engine driving each output pin
        self.open_drain = 0              # per-pin open-drain mask

    def load(self, addr, words):
        for i, w in enumerate(words):
            self.imem[(addr + i) % IMEM_WORDS] = w & 0xFFFFFF

    def step(self, pins_in):
        pins = self.sync2                # engines see the 2-cycle-delayed value
        for e in self.engines:
            e.step(pins, self.time)
        self.events.commit()
        self.sync2, self.sync1 = self.sync1, pins_in & 0xFFFF
        self.time = (self.time + 1) & MASK32

    def _pin_vectors(self):
        val = en = 0
        for p in range(NPINS):
            e = self.engines[self.owner[p]]
            v, o = (e.out_val >> p) & 1, (e.out_en >> p) & 1
            if (self.open_drain >> p) & 1:      # drive low only
                o, v = o & (v ^ 1), 0
            val |= v << p
            en |= o << p
        return val, en

    @property
    def pins_out(self):
        return self._pin_vectors()[0]

    @property
    def pins_oe(self):
        return self._pin_vectors()[1]
