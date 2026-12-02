#!/usr/bin/env python3
# SPDX-FileCopyrightText: © 2026 Melvin Biju
# SPDX-License-Identifier: Apache-2.0
"""ProtoEmu assembler and disassembler (ISA v0.2, docs/isa.md).

Usage:
    python sw/pe_asm.py prog.pe            # print hex words
    python sw/pe_asm.py prog.pe -o out.hex # write one hex word per line
    python sw/pe_asm.py -d out.hex         # disassemble

Syntax (one instruction per line, ';' or '//' starts a comment):
    label:
    .side_set N          side-set bits taken from the delay/side field (0-3)
    .wrap_target / .wrap program wrap bounds
    .define NAME VALUE
    <instr> [side V] [[DELAY]]
"""

import argparse
import re
import sys
from dataclasses import dataclass, field

IMEM_WORDS = 32
OP = dict(jmp=0, wait=1, in_=2, out=3, pushpull=4, mov=5, set=6, alu=7, evt=8, crc=9)

JMP_COND = {"": 0, "!x": 1, "x--": 2, "!y": 3, "y--": 4, "x!=y": 5, "pin": 6, "!pin": 7,
            "!osre": 8, "rx": 9, "z": 10, "!z": 11, "evt": 12, "to": 13, "stuff": 14, "txe": 15}
WAIT_SRC = {"gpio": 0, "pin": 1, "evt": 2, "edge": 3, "pattern": 4}
IN_SRC = {"pins": 0, "x": 1, "y": 2, "null": 3, "isr": 4, "osr": 5}
OUT_DST = {"pins": 0, "x": 1, "y": 2, "null": 3, "pindirs": 4, "pc": 5, "isr": 6}  # 7 reserved
MOV_DST = {"pins": 0, "x": 1, "y": 2, "pindirs": 3, "pc": 5, "isr": 6, "osr": 7}  # 4 reserved
MOV_SRC = {"pins": 0, "x": 1, "y": 2, "null": 3, "status": 4, "isr": 5, "osr": 6, "crc": 7,
           "time": 8}
MOV_OP = {"": 0, "~": 1, "::": 2}
SET_DST = {"pins": 0, "x": 1, "y": 2, "pindirs": 3}
ALU_OP = {"add": 0, "cmpeq": 1, "cmplt": 2, "and": 3}
EVT_OP = {"set": 0, "clr": 1, "pulse": 2}
CRC_OP = {"reset": 0, "on": 1, "off": 2}


class AsmError(Exception):
    pass


@dataclass
class Program:
    words: list = field(default_factory=list)
    side_count: int = 0
    wrap_bottom: int = 0
    wrap_top: int = -1
    labels: dict = field(default_factory=dict)
    origin: int = 0

    def __post_init__(self):
        if self.wrap_top < 0:
            self.wrap_top = max(len(self.words) - 1, 0)


def _int(tok, defines, what="value"):
    """Integer, .define name, or a simple expression of those with + - * << >> ( )."""
    tok = tok.strip()
    if tok in defines:
        return defines[tok]
    try:
        return int(tok, 0)
    except ValueError:
        pass
    if re.fullmatch(r"[\w\s+\-*()<>]+", tok):
        expr = re.sub(r"[A-Za-z_]\w*", lambda m: str(defines[m.group()]) if m.group() in defines
                      else m.group(), tok)
        if re.fullmatch(r"[0-9xXa-fA-FbB\s+\-*()<>]+", expr):
            try:
                return int(eval(expr, {"__builtins__": {}}))   # digits and operators only
            except Exception:
                pass
    raise AsmError(f"bad {what} '{tok}'")


def _check(v, lo, hi, what):
    if not lo <= v <= hi:
        raise AsmError(f"{what} {v} out of range {lo}..{hi}")
    return v


def _strip_comment(line):
    return re.split(r";|//", line, maxsplit=1)[0].strip()


def assemble(src: str, origin: int = 0, defines: dict = None) -> Program:
    """Assemble `src` to run at instruction-memory address `origin` (labels and wrap are
    offset). `defines` override `.define` values in the source (e.g. an I2C address)."""
    overrides = dict(defines or {})
    defines, labels = dict(overrides), {}
    side_count, wrap_bottom, wrap_top = 0, 0, None
    lines = []  # (lineno, text) of instructions

    # pass 1: directives, labels, addresses
    for n, raw in enumerate(src.splitlines(), 1):
        line = _strip_comment(raw)
        while (m := re.match(r"^([A-Za-z_]\w*)\s*:(.*)$", line)):
            if m.group(1) in labels:
                raise AsmError(f"line {n}: duplicate label '{m.group(1)}'")
            labels[m.group(1)] = len(lines)
            line = m.group(2).strip()
        if not line:
            continue
        if line.startswith("."):
            parts = line.split()
            d = parts[0].lower()
            try:
                if d == ".side_set":
                    side_count = _check(_int(parts[1], defines), 0, 3, ".side_set")
                elif d == ".wrap_target":
                    wrap_bottom = len(lines)
                elif d == ".wrap":
                    wrap_top = len(lines) - 1
                elif d == ".define":
                    if parts[1] not in overrides:
                        defines[parts[1]] = _int(" ".join(parts[2:]), defines)
                elif d == ".program":
                    pass
                else:
                    raise AsmError(f"unknown directive {d}")
            except (IndexError, AsmError) as e:
                raise AsmError(f"line {n}: {e}") from None
            continue
        lines.append((n, line))

    if origin + len(lines) > IMEM_WORDS:
        raise AsmError(f"program has {len(lines)} instructions at origin {origin}, "
                       f"memory holds {IMEM_WORDS}")
    labels = {k: v + origin for k, v in labels.items()}

    # pass 2: encode
    words = []
    for n, line in lines:
        try:
            words.append(_encode(line, labels, defines, side_count))
        except AsmError as e:
            raise AsmError(f"line {n}: {e}: '{line}'") from None
    if wrap_top is None:
        wrap_top = max(len(words) - 1, 0)
    return Program(words, side_count, wrap_bottom + origin, wrap_top + origin, labels, origin)


def _encode(line, labels, defines, side_count):
    # trailing [delay] and side V
    delay = 0
    m = re.search(r"\[\s*([^\]]+)\]\s*$", line)
    if m:
        delay = _int(m.group(1), defines, "delay")
        line = line[: m.start()].strip()
    side = None
    m = re.search(r"\bside\s+(\S+)\s*$", line, re.I)
    if m:
        side = _int(m.group(1), defines, "side value")
        line = line[: m.start()].strip()
    if side is not None and side_count == 0:
        raise AsmError("'side' used without .side_set")
    if side_count and side is None:
        side = 0
    delay_bits = 6 - side_count
    _check(delay, 0, (1 << delay_bits) - 1, "delay")
    ds = delay
    if side_count:
        _check(side, 0, (1 << side_count) - 1, "side value")
        ds |= side << delay_bits

    mnem, _, rest = line.partition(" ")
    mnem = mnem.lower()
    args = [a.strip() for a in rest.split(",")] if rest.strip() else []

    def word(op, operands):
        return (op << 20) | (ds << 14) | operands

    def lookup(table, key, what):
        k = key.lower().replace(" ", "")
        if k not in table:
            raise AsmError(f"unknown {what} '{key}' (expected one of {', '.join(t for t in table if t)})")
        return table[k]

    if mnem == "jmp":
        if len(args) == 1:
            cond_tok, target = "", args[0]
        elif len(args) == 2:
            cond_tok, target = args
        else:
            raise AsmError("jmp takes [cond,] target")
        arg = 0
        ct = cond_tok.lower().split()
        if ct and ct[0] == "evt":
            if len(ct) != 2:
                raise AsmError("use 'jmp evt N, target'")
            arg = _check(_int(ct[1], defines), 0, 7, "event")
            cond = JMP_COND["evt"]
        else:
            cond = lookup(JMP_COND, cond_tok, "jmp condition")
        addr = labels[target] if target in labels else _int(target, defines, "jump target")
        _check(addr, 0, IMEM_WORDS - 1, "jump target")
        return word(OP["jmp"], (cond << 10) | (arg << 6) | addr)

    if mnem == "wait":
        toks = rest.replace(",", " ").split()
        flags = {t.lower() for t in toks if t.lower() in ("timeout", "sync")}
        toks = [t for t in toks if t.lower() not in ("timeout", "sync")]
        if len(toks) < 3:
            raise AsmError("wait takes POL SRC ARG [timeout] [sync]")
        pol = _check(_int(toks[0], defines), 0, 1, "polarity")
        src = lookup(WAIT_SRC, toks[1], "wait source")
        if src == WAIT_SRC["pattern"]:
            if len(toks) != 4:
                raise AsmError("wait POL pattern MASK, MATCH")
            mask = _check(_int(toks[2], defines), 0, 15, "mask")
            match = _check(_int(toks[3], defines), 0, 15, "match")
            if match & ~mask:
                raise AsmError("pattern match has bits outside mask")
            arg = (mask << 4) | match
        else:
            if len(toks) != 3:
                raise AsmError("too many wait operands")
            hi = 7 if src == WAIT_SRC["evt"] else 15
            arg = _check(_int(toks[2], defines), 0, hi, "wait index")
        return word(OP["wait"], (pol << 13) | (src << 10) | (("timeout" in flags) << 9)
                    | (("sync" in flags) << 8) | arg)

    if mnem in ("in", "out"):
        if len(args) != 2:
            raise AsmError(f"{mnem} takes SRC/DST, COUNT")
        table = IN_SRC if mnem == "in" else OUT_DST
        sel = lookup(table, args[0], "in source" if mnem == "in" else "out destination")
        cnt = _check(_int(args[1], defines), 1, 32, "bit count") & 31
        return word(OP["in_" if mnem == "in" else "out"], (sel << 11) | cnt)

    if mnem in ("push", "pull"):
        opts = {t.lower() for t in rest.split()}
        ok = {"iffull", "block", "noblock"} if mnem == "push" else {"ifempty", "block", "noblock"}
        if opts - ok:
            raise AsmError(f"unknown {mnem} option(s) {opts - ok}")
        block = 0 if "noblock" in opts else 1
        ifc = 1 if (opts & {"iffull", "ifempty"}) else 0
        return word(OP["pushpull"], ((mnem == "pull") << 13) | (ifc << 12) | (block << 11))

    if mnem == "nop":
        if args:
            raise AsmError("nop takes no operands")
        return word(OP["mov"], (MOV_DST["y"] << 11) | (MOV_SRC["y"] << 5))

    if mnem == "mov":
        if len(args) != 2:
            raise AsmError("mov takes DST, [op]SRC")
        dst = lookup(MOV_DST, args[0], "mov destination")
        s = args[1].replace(" ", "")
        op = ""
        for p in ("::", "~", "!"):
            if s.startswith(p):
                op, s = ("~" if p == "!" else p), s[len(p):]
                break
        src = lookup(MOV_SRC, s, "mov source")
        return word(OP["mov"], (dst << 11) | (MOV_OP[op] << 9) | (src << 5))

    if mnem == "set":
        if len(args) != 2:
            raise AsmError("set takes DST, IMM")
        dst = lookup(SET_DST, args[0], "set destination")
        # a label is allowed as the immediate: `set y, ret` + `mov pc, y` returns there
        imm = labels[args[1]] if args[1] in labels else _int(args[1], defines)
        imm = _check(imm, 0, 255, "set immediate")
        return word(OP["set"], (dst << 11) | imm)

    if mnem in ("add", "sub", "cmpeq", "cmplt", "and"):
        if len(args) != 2 or args[0].lower() not in ("x", "y"):
            raise AsmError(f"{mnem} takes X|Y, IMM")
        imm = _int(args[1], defines)
        if mnem == "sub":
            imm, mnem = -imm, "add"
        if mnem in ("add", "cmpeq"):
            _check(imm, -512, 511, "immediate")
        else:
            _check(imm, 0, 1023, "immediate")
        return word(OP["alu"], ((args[0].lower() == "y") << 13) | (ALU_OP[mnem] << 10)
                    | (imm & 0x3FF))

    if mnem == "evt":
        toks = rest.replace(",", " ").split()
        irq = 1 if "irq" in [t.lower() for t in toks] else 0
        toks = [t for t in toks if t.lower() != "irq"]
        if len(toks) != 2:
            raise AsmError("evt takes set|clr|pulse N [irq]")
        op = lookup(EVT_OP, toks[0], "evt op")
        idx = _check(_int(toks[1], defines), 0, 7, "event")
        return word(OP["evt"], (op << 12) | (irq << 3) | idx)

    if mnem == "crc":
        if len(args) != 1:
            raise AsmError("crc takes reset|on|off")
        return word(OP["crc"], lookup(CRC_OP, args[0], "crc op") << 12)

    raise AsmError(f"unknown instruction '{mnem}'")


def _rev(table):
    return {v: k for k, v in table.items()}


def disassemble(w: int, side_count: int = 0) -> str:
    """Inverse of _encode, for round-trip checks and debug dumps."""
    op, ds, o = (w >> 20) & 0xF, (w >> 14) & 0x3F, w & 0x3FFF
    delay_bits = 6 - side_count
    delay = ds & ((1 << delay_bits) - 1)
    side = ds >> delay_bits
    if op == 0:
        cond, arg, addr = o >> 10, (o >> 6) & 0xF, o & 0x3F
        c = _rev(JMP_COND)[cond]
        c = f"evt {arg}" if c == "evt" else c
        s = f"jmp {c + ', ' if c else ''}{addr}"
    elif op == 1:
        pol, src, to, sy, arg = o >> 13, (o >> 10) & 7, (o >> 9) & 1, (o >> 8) & 1, o & 0xFF
        name = {v: k for k, v in WAIT_SRC.items()}.get(src, f"src{src}")
        a = f"{arg >> 4}, {arg & 15}" if name == "pattern" else str(arg)
        s = f"wait {pol} {name} {a}" + (" timeout" if to else "") + (" sync" if sy else "")
    elif op in (2, 3):
        sel, cnt = (o >> 11) & 7, (o & 31) or 32
        t = _rev(IN_SRC) if op == 2 else _rev(OUT_DST)
        s = f"{'in' if op == 2 else 'out'} {t.get(sel, f'sel{sel}')}, {cnt}"
    elif op == 4:
        pull, ifc, block = o >> 13, (o >> 12) & 1, (o >> 11) & 1
        s = ("pull" if pull else "push") + ((" ifempty" if pull else " iffull") if ifc else "") \
            + ("" if block else " noblock")
    elif op == 5:
        dst, mop, src = (o >> 11) & 7, (o >> 9) & 3, (o >> 5) & 0xF
        if dst == MOV_DST["y"] and src == MOV_SRC["y"] and mop == 0:
            s = "nop"
        else:
            s = f"mov {_rev(MOV_DST).get(dst, f'dst{dst}')}, {_rev(MOV_OP).get(mop, '?')}" \
                f"{_rev(MOV_SRC).get(src, f'src{src}')}"
    elif op == 6:
        s = f"set {_rev(SET_DST).get((o >> 11) & 7, '?')}, {o & 0xFF}"
    elif op == 7:
        reg, aop, imm = "xy"[o >> 13], (o >> 10) & 7, o & 0x3FF
        name = _rev(ALU_OP).get(aop, f"alu{aop}")
        if name in ("add", "cmpeq") and imm & 0x200:
            imm -= 0x400
        s = f"{name} {reg}, {imm}"
    elif op == 8:
        s = f"evt {_rev(EVT_OP).get((o >> 12) & 3, '?')} {o & 7}" + (" irq" if o & 8 else "")
    elif op == 9:
        s = f"crc {_rev(CRC_OP).get((o >> 12) & 3, '?')}"
    else:
        s = f".word 0x{w:06x}  ; reserved opcode"
    if side_count:
        s += f" side {side}"
    if delay:
        s += f" [{delay}]"
    return s


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("-o", "--output")
    ap.add_argument("-d", "--disassemble", action="store_true")
    ap.add_argument("--side-set", type=int, default=0, help="side-set count for -d")
    a = ap.parse_args(argv)
    if a.disassemble:
        for i, line in enumerate(open(a.file)):
            if line.strip():
                print(f"{i:2d}: {disassemble(int(line, 16), a.side_set)}")
        return 0
    try:
        prog = assemble(open(a.file).read())
    except AsmError as e:
        print(f"{a.file}: error: {e}", file=sys.stderr)
        return 1
    text = "".join(f"{w:06x}\n" for w in prog.words)
    if a.output:
        open(a.output, "w").write(text)
    else:
        sys.stdout.write(text)
    print(f"; {len(prog.words)}/{IMEM_WORDS} words, side_set={prog.side_count}, "
          f"wrap {prog.wrap_bottom}..{prog.wrap_top}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
