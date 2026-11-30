# SPDX-FileCopyrightText: © 2026 Melvin Biju
# SPDX-License-Identifier: Apache-2.0
"""Differential test: pe_engine RTL vs model/pe_model.py, compared every cycle.

Each trial picks a random configuration, a random program (mostly well-formed
instructions plus some completely random 24-bit words), random pin activity and
random host FIFO traffic, then runs RTL and model side by side and compares the
full architectural state after every clock edge.

Run:  cd test/engine && python -m pytest -q          (TRIALS=60 CYCLES=600 by default; full run: TRIALS=300)
"""

import os
import random
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
sys.path.insert(0, os.path.join(ROOT, "model"))
sys.path.insert(0, os.path.join(ROOT, "sw"))

from pe_asm import disassemble  # noqa: E402
from pe_model import Engine, Events, EngineConfig, MASK32  # noqa: E402

TRIALS = int(os.environ.get("TRIALS", "60"))
CYCLES = int(os.environ.get("CYCLES", "600"))
SEED = int(os.environ.get("SEED", "1"))

CFG_FIELDS = [f for f in EngineConfig.__dataclass_fields__ if f != "fifo_join"]

# ----------------------------------------------------------------------------
# functional coverage (collected from the model, which runs in lockstep with RTL)
# ----------------------------------------------------------------------------
JMP_NAMES = ["always", "!x", "x--", "!y", "y--", "x!=y", "pin", "!pin", "!osre", "rx", "z", "!z",
             "evt", "to", "stuff", "txe"]
WAIT_NAMES = ["gpio", "pin", "evt", "edge", "pattern"]
COV = {}


def cov(key):
    COV[key] = COV.get(key, 0) + 1


def cov_hook(e, word, done, tick, info):
    op, o = (word >> 20) & 15, word & 0x3FFF
    cov(f"op{op}.{'done' if done else 'stall'}")
    c = e.cfg
    if op == 0:
        cov(f"jmp.{JMP_NAMES[o >> 10]}.{'taken' if info['jump_to'] is not None else 'not'}")
    elif op == 1 and done:
        src = (o >> 10) & 7
        if src < 5:
            cov(f"wait.{WAIT_NAMES[src]}.met" if not e.to else "wait.timeout")
        if (o >> 8) & 1:
            cov("wait.sync")
        if not tick:
            cov("wait.done_between_ticks")
    elif op == 2 and done:
        if (o >> 11) & 7 == 0:
            cov("in.pins")
            if c.nrzi_rx:
                cov("in.nrzi")
            if info.get("drop"):
                cov("in.destuff_drop")
        if c.autopush and e.isr_count == 0:
            cov("in.autopush_fired")
    elif op == 3 and done:
        if c.autopull and info["c"].autopull:
            cov("out.autopull_mode")
        if (o >> 11) & 7 == 7:
            cov("out.exec")
        if (o >> 11) & 7 == 0 and c.nrzi_tx:
            cov("out.nrzi")
    elif op == 4:
        cov(f"{'pull' if (o >> 13) & 1 else 'push'}.{'done' if done else 'stall'}")
    elif op == 7 and done:
        cov(f"alu.{['add', 'cmpeq', 'cmplt', 'and'][(o >> 10) & 3] if (o >> 10) & 7 < 4 else 'reserved'}")
    if e.exec_word is not None and word == e.exec_word:
        cov("exec.ran")
    if c.side_count:
        cov("sideset")
    if e.crc_on and c.crc_feed_out | c.crc_feed_in and op in (2, 3) and (o & 31) == 1:
        cov("crc.feed_possible")


# must be hit at least once per run, or the test fails (the random generator lost reach)
REQUIRED = (
    [f"op{i}.done" for i in range(10)]
    + ["op1.stall", "op2.stall", "op3.stall", "op4.stall"]
    + [f"jmp.{n}.taken" for n in JMP_NAMES] + [f"jmp.{n}.not" for n in JMP_NAMES[1:]]
    + [f"wait.{n}.met" for n in WAIT_NAMES]
    + ["wait.timeout", "wait.sync", "wait.done_between_ticks", "in.pins", "in.nrzi",
       "in.destuff_drop", "in.autopush_fired", "out.exec", "out.nrzi", "exec.ran", "sideset",
       "push.done", "push.stall", "pull.done", "pull.stall",
       "alu.add", "alu.cmpeq", "alu.cmplt", "alu.and"]
)


# ----------------------------------------------------------------------------
# random stimulus
# ----------------------------------------------------------------------------
def rand_cfg(rng, plen):
    c = EngineConfig()
    c.clkdiv = rng.choice([0x100] * 6 + [0, 0x80, 0x180, 0x200, 0x2C0, 0x300, rng.randrange(0x100, 0x800)])
    c.wrap_bottom = 0 if rng.random() < 0.7 else rng.randrange(plen)
    c.wrap_top = plen - 1 if rng.random() < 0.8 else rng.randrange(c.wrap_bottom, 32)
    c.jmp_pin = rng.randrange(16)
    c.side_count = rng.choice([0, 0, 0, 1, 2, 3])
    c.in_shift_right = rng.random() < 0.5
    c.out_shift_right = rng.random() < 0.5
    c.autopush = rng.random() < 0.4
    c.push_thresh = rng.choice([8, 32, rng.randint(1, 32)])
    c.autopull = rng.random() < 0.4
    c.pull_thresh = rng.choice([8, 32, rng.randint(1, 32)])
    c.in_base = rng.randrange(16)
    c.out_base = rng.randrange(16)
    c.out_count = rng.randint(0, 16)
    c.set_base = rng.randrange(16)
    c.set_count = rng.randint(0, 8)
    c.side_base = rng.randrange(16)
    c.nrzi_tx = rng.random() < 0.3
    c.nrzi_rx = rng.random() < 0.3
    c.nrzi_toggle_on_one = rng.random() < 0.5
    c.stuff_len = rng.choice([0, 0, 1, 2, 3, 6, rng.randint(1, 15)])
    c.stuff_same = rng.random() < 0.5
    c.stuff_path_rx = rng.random() < 0.5
    c.destuff = rng.random() < 0.5
    c.crc_width = rng.choice([5, 8, 15, 16, 32, rng.randint(1, 32)])
    c.crc_poly = rng.getrandbits(32) & ((1 << c.crc_width) - 1)
    c.crc_reflect = rng.random() < 0.5
    c.crc_seed = rng.getrandbits(32)
    c.crc_feed_out = rng.random() < 0.6
    c.crc_feed_in = rng.random() < 0.6
    c.timeout = rng.choice([0, rng.randint(1, 20)])
    c.sync_load = rng.randrange(0, 0x400)
    return c


def rand_instr(rng, plen):
    ds = rng.choice([0, 0, 0, rng.randrange(64)])
    op = rng.choices(range(16), weights=[14, 10, 10, 10, 8, 10, 10, 8, 5, 4, 1, 1, 1, 1, 1, 1])[0]
    if op == 0:
        arg = rng.randrange(8) if rng.random() < 0.8 else rng.randrange(16)  # events 0-7 valid
        o = (rng.randrange(16) << 10) | (arg << 6) | rng.randrange(plen)
    elif op == 1:  # bias towards waits that can complete
        src = rng.choices(range(8), weights=[6, 6, 2, 6, 6, 1, 1, 1])[0]
        arg = rng.randrange(256) if src == 4 else rng.randrange(16)
        o = (rng.randrange(2) << 13) | (src << 10) | (rng.randrange(4) << 8) | arg
    elif op in (2, 3):
        n = rng.choice([1, 1, 1, 8, 32 & 31, rng.randrange(32)])
        o = (rng.randrange(8) << 11) | n
    else:
        o = rng.getrandbits(14)
    w = (op << 20) | (ds << 14) | o
    if rng.random() < 0.05:
        w = rng.getrandbits(24)
    return w


def enc(op, o, ds=0):
    return (op << 20) | (ds << 14) | o


def rand_snippet(rng, plen):
    """Short idiomatic sequences whose interesting outcome is rare in fully random code."""
    tgt = rng.randrange(plen)
    n = rng.randrange(8)
    k = rng.choice([
        # wait with timeout, then branch on TO
        [enc(1, (1 << 13) | (2 << 10) | (1 << 9) | n), enc(0, (13 << 10) | tgt)],
        # set an event, then consume it with jmp evt
        [enc(8, (0 << 12) | n), enc(0, (12 << 10) | (n << 6) | tgt)],
        # compare then branch both ways
        [enc(6, (1 << 11) | rng.randrange(4)), enc(7, (1 << 10) | rng.randrange(4)),
         enc(0, (rng.choice([10, 11]) << 10) | tgt)],
        # bits in from a pin (exercises NRZI / destuff / CRC when configured)
        [enc(2, 1), enc(2, 1), enc(2, 1), enc(0, (14 << 10) | tgt)],
        [enc(3, 1), enc(3, 1), enc(3, 1), enc(0, (14 << 10) | tgt)],
        # zero tests on X and Y with values that are sometimes zero
        [enc(6, (1 << 11) | rng.randrange(3)), enc(0, (rng.choice([1, 2]) << 10) | tgt)],
        [enc(6, (2 << 11) | rng.randrange(3)), enc(0, (rng.choice([3, 4]) << 10) | tgt)],
        # FIFO-status branches
        [enc(4, (1 << 11)), enc(0, (9 << 10) | tgt)],
        [enc(4, (1 << 13) | (1 << 11)), enc(0, (15 << 10) | tgt)],
    ])
    return k


def rand_program(rng):
    plen = rng.randint(3, 32)
    prog = []
    while len(prog) < plen:
        if rng.random() < 0.25:
            prog += rand_snippet(rng, plen)
        else:
            prog.append(rand_instr(rng, plen))
    return prog[:plen], plen


# ----------------------------------------------------------------------------
# RTL access
# ----------------------------------------------------------------------------
STATE = {  # model attribute -> RTL register in pe_engine
    "pc": "r_pc", "x": "r_x", "y": "r_y", "isr": "r_isr", "osr": "r_osr",
    "isr_count": "r_isr_count", "osr_count": "r_osr_count", "z": "r_z", "to": "r_to",
    "acc": "r_acc", "dly": "r_dly", "crc": "r_crc", "crc_on": "r_crc_on", "run": "r_run",
    "run_last": "r_run_last", "nrzi_tx_level": "r_nrzi_tx_level",
    "nrzi_rx_prev": "r_nrzi_rx_prev", "out_val": "r_out_val", "out_en": "r_out_en",
    "waiting": "r_waiting",
}


def rtl_state(dut):
    d = dut.dut
    s = {k: int(getattr(d, v).value) for k, v in STATE.items()}
    s["exec"] = int(d.r_exec_word.value) if int(d.r_exec_valid.value) else None
    s["ev_flags"] = int(dut.u_ev.flags.value)
    s["irq"] = int(dut.u_ev.irq.value)
    s["tx_level"] = int(dut.u_tx.cnt.value)
    s["rx_level"] = int(dut.u_rx.cnt.value)
    return s


def model_state(e, ev):
    s = {k: int(getattr(e, k)) for k in STATE}
    s["exec"] = e.exec_word
    s["ev_flags"] = ev.flags
    s["irq"] = ev.irq
    s["tx_level"] = len(e.tx_fifo)
    s["rx_level"] = len(e.rx_fifo)
    return s


async def run_trial(dut, rng, trial):
    prog, plen = rand_program(rng)
    prog = prog + [0] * (32 - plen)
    p_push = rng.choice([0.0, 0.1, 0.3, 0.9])    # host FIFO traffic varies per trial
    p_pop = rng.choice([0.0, 0.05, 0.3, 0.9])
    cfg = rand_cfg(rng, plen)

    # ---- model
    imem = list(prog)
    ev = Events()
    e = Engine(0, imem, ev)
    e.cfg = cfg
    e.hook = cov_hook
    e.enable()

    # ---- RTL: reset, load imem, apply config
    dut.rst_n.value = 0
    dut.en.value = 0
    dut.host_tx_push.value = 0
    dut.host_rx_pop.value = 0
    dut.pins.value = 0
    for f in CFG_FIELDS:
        getattr(dut, f"cfg_{f}").value = int(getattr(cfg, f))
    for a, w in enumerate(prog):
        dut.imem_we.value = 1
        dut.imem_waddr.value = a
        dut.imem_wdata.value = w
        await FallingEdge(dut.clk)
    dut.imem_we.value = 0
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    dut.en.value = 1

    pins = rng.getrandbits(16)
    flip = rng.choice([0.02, 0.05, 0.2])
    history = []
    for t in range(CYCLES):
        # ---- choose stimulus for this cycle (decided from pre-edge state)
        for b in range(16):
            if rng.random() < flip:
                pins ^= 1 << b
        push = rng.random() < p_push
        push_val = rng.getrandbits(32)
        pop = len(e.rx_fifo) > 0 and rng.random() < p_pop
        dut.pins.value = pins
        dut.host_tx_push.value = int(push)
        dut.host_tx_data.value = push_val
        dut.host_rx_pop.value = int(pop)
        rtl_head = None
        if pop:
            await ReadOnly()
            rtl_head = int(dut.rx_head.value)

        # ---- model: engine step, event commit, then host FIFO operations
        word = e.exec_word if e.exec_word is not None else imem[e.pc]
        history.append(f"t={t:4d} pc={e.pc:2d} dly={e.dly:2d} {disassemble(word, cfg.side_count)}")
        e.step(pins, t)
        ev.commit()
        if push:
            e.host_push(push_val)
        model_pop = e.host_pop() if pop else None

        await RisingEdge(dut.clk)
        await ReadOnly()
        rs, ms = rtl_state(dut), model_state(e, ev)
        bad = {k: (rs[k], ms[k]) for k in ms if rs[k] != ms[k]}
        if pop and rtl_head != model_pop:
            bad["popped"] = (rtl_head, model_pop)
        if bad:
            msg = [f"trial {trial} cycle {t}: RTL != model"]
            msg += [f"  {k}: rtl={a!r} model={b!r}" for k, (a, b) in bad.items()]
            msg += ["  config: " + ", ".join(f"{f}={getattr(cfg, f)}" for f in CFG_FIELDS)]
            msg += ["  last instructions:"] + ["    " + h for h in history[-12:]]
            raise AssertionError("\n".join(msg))
        await FallingEdge(dut.clk)


@cocotb.test()
async def test_engine_matches_model(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    await FallingEdge(dut.clk)
    rng = random.Random(SEED)
    for trial in range(TRIALS):
        await run_trial(dut, rng, trial)
        if (trial + 1) % 10 == 0 or trial + 1 == TRIALS:
            print(f"  trial {trial + 1}/{TRIALS} ok", flush=True)
    dut._log.info(f"{TRIALS} trials x {CYCLES} cycles: RTL matches model every cycle")
    width = max(len(k) for k in COV)
    report = "\n".join(f"  {k:{width}s} {COV[k]:7d}" for k in sorted(COV))
    dut._log.info("functional coverage:\n" + report)
    missing = [k for k in REQUIRED if COV.get(k, 0) == 0]
    if TRIALS >= 300:  # short runs are smoke tests; coverage closure is checked on full runs
        assert not missing, f"coverage holes (stimulus never reached): {missing}"
    elif missing:
        dut._log.warning(f"short run, not yet covered: {missing}")
