"""Collect the executable's function starts from binary evidence, without Ghidra.

The executable has no symbol table for its own functions. This tool reads the evidence
listed in ``docs/binary.md`` (Function boundaries) straight from the NSO and writes one
row per start with every kind of evidence that supports it:

``exidx``
    A ``.ARM.exidx`` entry (located through the ``MOD0`` header's ``eh_frame_hdr``
    fields). A merged entry marks the start of a run of functions, not each of them.
``reloc``
    An ``R_ARM_RELATIVE`` target in ``.text``: a function whose address is stored in
    data (vtable slots, function-pointer tables, ``.init_array``).
``export``
    A function the module exports in ``.dynsym``.
``entry``
    The target of the branch at the start of ``.text``, when there is one. In this
    image the first word is zero: the module header (the ``MOD0`` offset and block)
    holds no code, and no function starts before its end.
``bl``
    The target of a ``bl`` in code reached from another start.
``tail``
    The target of a ``b`` that leaves the function: a known start, an address before
    the function's start or at or past the next known start, or, inside the range, the
    target of a ``b`` right after an epilogue that restores ``lr`` (``pop {…, lr}``,
    ``ldr lr, [sp], #4``) under the same condition, when the code cannot fall through
    into it (see below).
``adr``
    A ``.text`` address computed in code: a pool literal added to ``pc``
    (``ldr rM, =off`` then ``add rD, pc, rM``), or ``add``/``sub rD, pc, #imm`` to an
    address outside the function (inside it, that form is a jump-table base).

The last three come from following the code: starting at every known start, the walker
decodes A32 instructions along every path it can see (fall-through, intra-function
branches, jump tables) and never steps into literal-pool words, a known start or the
PLT. Branches decoded from pool words are therefore never counted. New starts shrink
their neighbours' ranges, so the walk repeats until no start is added.

A ``b`` inside the function's range is normally an internal branch. Right after an
epilogue that restores ``lr`` under the same condition (``pop``/``b``, ``popne``/``bne``)
the function leaves on that path, so it is a tail call, unless the target is a shared
ending the function also reaches by falling through. A different condition (``pop``
then ``bne``) is a function that dropped its frame early and goes on without one. The
target counts as a start only when the word before it cannot fall through: an
unconditional return or branch, a literal-pool word, or zero. Pool words are known only once a pass is over,
so these targets are decided between passes.

Known limits: a tail call from a function that never saves ``lr`` (a leaf) looks like
an internal branch and is not found. Unreferenced functions inside a merged
``.ARM.exidx`` run are found later, by the byte accounting (``docs/ledger.md``,
Function boundaries).

The output is deterministic: ``addr  evidence`` (8-digit hex, then a comma list in the
fixed order above), sorted by address. The PLT is linker output and never a start.

Usage::

    python3 tools/nso/function_starts.py                  # writes baserom/work/starts/starts.tsv
    python3 tools/nso/function_starts.py --nso X -o Y.tsv
"""

from __future__ import annotations

import argparse
import bisect
import heapq
import struct
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools" / "ledger"))

import gotmap  # noqa: E402
from gotmap import BASE, Image  # noqa: E402

DEFAULT_NSO = REPO / "baserom" / "main.nso"
DEFAULT_OUT = REPO / "baserom" / "work" / "starts" / "starts.tsv"

# The MOD0 block: magic and six 32-bit offsets. It sits a word or two into ``.text``.
MOD0_SIZE = 28
MOD0_MAX_OFFSET = 0x10

EVIDENCE = ("exidx", "reloc", "export", "entry", "bl", "tail", "adr")

# The ARM PLT header (``str lr, [sp, #-4]!`` and four more words) precedes the stubs.
PLT_HEADER_FIRST = 0xE52DE004
PLT_HEADER_SIZE = 20

STT_FUNC = 2
MAX_PASSES = 20
MAX_JUMP_TABLE = 4096
JUMP_TABLE_LOOKBACK = 48
JUMP_TABLE_GAP = 16  # most pool words between a dispatch and its table
MASK = 0xFFFFFFFF


class StartsError(Exception):
    pass


# --- the image ------------------------------------------------------------------------

class Text:
    """``.text`` as words, with the range in which functions can start."""

    def __init__(self, base: int, blob: bytes, code_end: int, code_start: int | None = None):
        self.base = base
        self.code_start = base if code_start is None else code_start
        self.end = base + len(blob)
        self.code_end = code_end
        self.words = struct.unpack(f"<{len(blob) // 4}I", blob[:len(blob) // 4 * 4])

    def word(self, addr: int) -> int:
        return self.words[(addr - self.base) >> 2]

    def is_code(self, addr: int) -> bool:
        """Whether ``addr`` can be a function start: aligned, in ``.text`` after the module
        header, before the PLT."""
        return self.code_start <= addr < self.code_end and not addr & 3

    def readable(self, addr: int) -> bool:
        return self.base <= addr < self.end and not addr & 3


def plt_start(image: Image) -> int:
    """The first PLT address: the header before the first stub, or the first stub."""
    stubs = gotmap.plt_stubs(image)
    if not stubs:
        base, blob = image.sections["text"]
        return base + len(blob)
    first = min(stubs)
    header = first - PLT_HEADER_SIZE
    if image.contains(header) and image.u32(header) == PLT_HEADER_FIRST:
        return header
    return first


def text_of(image: Image) -> Text:
    if "text" not in image.sections:
        raise StartsError("image has no .text section")
    base, blob = image.sections["text"]
    return Text(base, blob, plt_start(image), header_end(image))


def header_end(image: Image) -> int:
    """The first address after the module header at the start of ``.text``: the entry
    word, the ``MOD0`` offset and the ``MOD0`` block (magic and six offsets)."""
    base = image.sections["text"][0]
    mod0 = gotmap.mod0_address(image)
    return mod0 + MOD0_SIZE if mod0 - base <= MOD0_MAX_OFFSET else base


def entry_starts(text: Text) -> set[int]:
    """The target of an unconditional ``b`` in the first word of ``.text``, if any."""
    word = text.word(text.base)
    if word & 0x0F000000 == 0x0A000000 and word >> 28 == 0xE:
        target = _branch_target(text.base, word)
        if text.is_code(target):
            return {target}
    return set()


# --- static evidence ------------------------------------------------------------------

def _prel31(image: Image, addr: int) -> int:
    value = image.u32(addr) & 0x7FFFFFFF
    if value & 0x40000000:
        value -= 0x80000000
    return (addr + value) & MASK


def exidx_range(image: Image) -> tuple[int, int]:
    """``(start, end)`` of ``.ARM.exidx`` from the ``MOD0`` ``eh_frame_hdr`` fields."""
    mod0 = gotmap.mod0_address(image)
    start = mod0 + struct.unpack("<i", image.read(mod0 + 16))[0]
    end = mod0 + struct.unpack("<i", image.read(mod0 + 20))[0]
    if end < start or (end - start) % 8:
        raise StartsError(f".ARM.exidx range 0x{start:08x}-0x{end:08x} is malformed")
    return start, end


def exidx_starts(image: Image, text: Text) -> set[int]:
    start, end = exidx_range(image)
    return {t for t in (_prel31(image, e) for e in range(start, end, 8)) if text.is_code(t)}


def relocation_starts(image: Image, text: Text, dynamic: dict[int, int]) -> set[int]:
    """``R_ARM_RELATIVE`` targets in ``.text``, from words stored outside ``.text``."""
    out = set()
    for _table, entries in gotmap._tables(image, dynamic):
        for r_offset, r_info in entries:
            if r_info & 0xFF != gotmap.R_ARM_RELATIVE:
                continue
            where = BASE + r_offset
            if text.base <= where < text.end or not image.contains(where):
                continue
            value = image.u32(where)
            target = value + BASE if value < BASE else value
            if text.is_code(target):
                out.add(target)
    return out


def export_starts(text: Text, symbols: list[dict]) -> set[int]:
    out = set()
    for s in symbols:
        if not s["defined"] or s["type"] != STT_FUNC:
            continue
        addr = s["value"] + BASE if s["value"] < BASE else s["value"]
        if text.is_code(addr):
            out.add(addr)
    return out


# --- A32 decoding ---------------------------------------------------------------------

def _imm32(imm12: int) -> int:
    return gotmap._imm32(imm12)


def _branch_target(pc: int, word: int) -> int:
    offset = word & 0xFFFFFF
    if offset & 0x800000:
        offset -= 0x1000000
    return (pc + 8 + offset * 4) & MASK


def _is_cmp_imm(word: int) -> bool:
    return word & 0x0FF0F000 == 0x03500000


def _is_adr_add(word: int) -> bool:
    """``add rD, pc, #imm``."""
    return word & 0x0FFF0000 == 0x028F0000


def _restores_lr(word: int) -> bool:
    """An epilogue that reloads ``lr`` from the stack without returning.

    ``pop {…, lr}`` (``ldm sp!`` with ``lr`` and without ``pc``) or ``ldr lr, [sp], #4``;
    the condition is not checked here.
    """
    if word & 0x0FFF0000 == 0x08BD0000:
        return bool(word & (1 << 14)) and not word & (1 << 15)
    return word & 0x0FFFFFFF == 0x049DE004


def _ends_flow(word: int) -> bool:
    """An unconditional instruction after which execution never falls through."""
    if word >> 28 != 0xE:
        return False
    op3 = (word >> 25) & 7
    if op3 == 5:
        return not word & (1 << 24)                      # b
    if word & 0x0FFFFFF0 == 0x012FFF10:                  # bx
        return True
    if op3 == 4:                                         # ldm with pc
        return bool(word & (1 << 20) and word & (1 << 15))
    if op3 == 2 and word & (1 << 20) and (word >> 12) & 0xF == 15:  # ldr pc
        return True
    if word & 0x0FF000F0 == 0x07F000F0:                  # udf
        return True
    return word & 0x0FFFFFFF == 0x01A0F00E               # mov pc, lr


class Walker:
    """Follows code from known starts; collects new starts and literal-pool words."""

    def __init__(self, text: Text):
        self.text = text
        self.pool: set[int] = set()
        self.found: dict[int, set[str]] = {}
        self.unresolved_tables = 0
        # Targets of a `b` after an `lr` epilogue inside the function's range.
        self.epilogue_targets: set[int] = set()

    def _add(self, addr: int, kind: str) -> None:
        if self.text.is_code(addr):
            self.found.setdefault(addr, set()).add(kind)

    def _pool(self, addr: int, size: int) -> None:
        for a in range(addr & ~3, addr + size, 4):
            if self.text.readable(a):
                self.pool.add(a)

    def _jump_table(self, pc: int, word: int, limit: int, heap: list[int]) -> bool:
        """``add pc, rA, rB`` over a table of offsets from the table's own start.

        The table follows the dispatch, sometimes after a few literal-pool words;
        ``add rT, pc, #k`` gives its base and the nearest ``cmp rX, #n`` before the
        dispatch gives ``n + 1`` entries. Without a bound, the entries are read while
        they are plausible: aligned, past the table read so far, and inside the function.
        """
        text = self.text
        regs = {(word >> 16) & 0xF, word & 0xF}
        base = count = None
        for back in range(1, JUMP_TABLE_LOOKBACK + 1):
            prev = pc - 4 * back
            if prev < text.base:
                break
            w = text.word(prev)
            if base is None and _is_adr_add(w) and (w >> 12) & 0xF in regs:
                value = (prev + 8 + _imm32(w & 0xFFF)) & MASK
                if pc < value <= pc + 4 * JUMP_TABLE_GAP and not value & 3:
                    base = value
            if count is None and _is_cmp_imm(w):
                count = _imm32(w & 0xFFF) + 1
            if base is not None and count is not None:
                break
        if base is None or (count is not None and count > MAX_JUMP_TABLE):
            self.unresolved_tables += 1
            return False
        bounded = count is not None
        for i in range(count if bounded else MAX_JUMP_TABLE):
            entry = base + 4 * i
            if not text.readable(entry):
                break
            offset = text.word(entry)
            target = (base + offset) & MASK
            if not bounded and (offset & 3 or offset < 4 * (i + 1) or not base < target < limit):
                break
            self.pool.add(entry)
            if text.is_code(target):
                heapq.heappush(heap, target)
        return True

    def walk(self, start: int, limit: int, known: set[int]) -> None:
        """Follow the function at ``start``; ``limit`` is the next known start."""
        text = self.text
        seen: set[int] = set()
        heap = [start]
        while heap:
            pc = heapq.heappop(heap)
            literals: dict[int, int] = {}
            while True:
                if pc in seen or not text.is_code(pc) or pc in self.pool:
                    break
                if pc != start and pc in known:
                    break
                seen.add(pc)
                if not self._step(pc, text.word(pc), start, limit, literals, heap):
                    break
                pc += 4

    def _step(self, pc: int, w: int, start: int, limit: int,
              literals: dict[int, int], heap: list[int]) -> bool:
        """Decode one instruction; return whether the path falls through."""
        cond = w >> 28
        always = cond == 0xE
        op3 = (w >> 25) & 7
        if cond == 0xF:
            return True  # unconditional space (blx imm, pld, …): no A32 flow here

        if op3 == 5:  # b / bl
            target = _branch_target(pc, w)
            if w & (1 << 24):
                self._add(target, "bl")
                return True
            if start <= target < limit:
                heapq.heappush(heap, target)
                if pc > start and target != start:
                    before = self.text.word(pc - 4)
                    if _restores_lr(before) and before >> 28 == cond:
                        self.epilogue_targets.add(target)
            else:
                self._add(target, "tail")
            return not always

        if w & 0x0FFFFFF0 == 0x012FFF10:  # bx rm
            return not always
        if w & 0x0FFFFFF0 == 0x012FFF30:  # blx rm
            return True

        if op3 == 4:  # ldm / stm
            if w & (1 << 20) and w & (1 << 15):
                return not always
            return True

        if op3 == 3 and w & 0x10:  # media space: udiv, sdiv, ubfx, udf, …
            if w & 0x0FF000F0 == 0x07F000F0:  # udf
                return not always
            return True

        if op3 in (2, 3):  # ldr / str
            load = w & (1 << 20)
            rn = (w >> 16) & 0xF
            rd = (w >> 12) & 0xF
            if load and rn == 15 and op3 == 2:
                offset = w & 0xFFF
                addr = pc + 8 + (offset if w & (1 << 23) else -offset)
                if not w & (1 << 22):
                    self._pool(addr, 4)
                    if rd != 15 and self.text.readable(addr):
                        literals[rd] = self.text.word(addr)
                if rd == 15:
                    return not always
                return True
            if load:
                if rd == 15:
                    return not always
                literals.pop(rd, None)
            return True

        if op3 == 6:  # coprocessor: vldr literal marks pool words
            if w & 0x0F3F0E00 == 0x0D1F0A00:
                offset = (w & 0xFF) * 4
                addr = pc + 8 + (offset if w & (1 << 23) else -offset)
                self._pool(addr, 8 if w & 0x100 else 4)
            return True

        if op3 in (0, 1):
            if op3 == 0 and w & 0x90 == 0x90:  # multiplies, extra loads and stores
                if w & 0x0F7F00F0 == 0x014F00D0:  # ldrd literal
                    offset = ((w >> 4) & 0xF0) | (w & 0xF)
                    addr = pc + 8 + (offset if w & (1 << 23) else -offset)
                    self._pool(addr, 8)
                return True
            opcode = (w >> 21) & 0xF
            if 8 <= opcode <= 11:  # tst, teq, cmp, cmn; with S clear: msr, movw, movt, …
                if not w & (1 << 20) and op3 == 1 and opcode in (8, 10):  # movw / movt
                    literals.pop((w >> 12) & 0xF, None)
                return True
            rd = (w >> 12) & 0xF
            rn = (w >> 16) & 0xF
            imm = op3 == 1
            if rn == 15 and rd != 15:
                if imm and opcode in (2, 4):  # sub / add rD, pc, #imm
                    # Inside the function this is a jump-table base, not an address.
                    value = _imm32(w & 0xFFF)
                    target = (pc + 8 + (value if opcode == 4 else -value)) & MASK
                    if not start <= target < limit:
                        self._add(target, "adr")
                elif not imm and opcode == 4 and w & 0xFF0 == 0 and (w & 0xF) in literals:
                    self._add((pc + 8 + literals[w & 0xF]) & MASK, "adr")
            if rd == 15:
                if not imm and opcode == 4 and w & 0xFF0 == 0:
                    self._jump_table(pc, w, limit, heap)
                return not always
            literals.pop(rd, None)
            return True

        return True


# --- collection -----------------------------------------------------------------------

def cannot_fall_into(text: Text, pool: set[int], addr: int) -> bool:
    """Whether the word before ``addr`` cannot fall through into it."""
    prev = addr - 4
    if prev < text.base:
        return True
    word = text.word(prev)
    return prev in pool or word == 0 or _ends_flow(word)


def collect(image: Image) -> tuple[dict[int, set[str]], dict]:
    """``start -> evidence kinds`` for the image, and run statistics."""
    text = text_of(image)
    dynamic = gotmap.dynamic_entries(image)
    symbols = gotmap.read_symbols(image, dynamic)

    starts: dict[int, set[str]] = {}

    def add(addrs: set[int], kind: str) -> None:
        for a in addrs:
            starts.setdefault(a, set()).add(kind)

    add(exidx_starts(image, text), "exidx")
    add(relocation_starts(image, text, dynamic), "reloc")
    add(export_starts(text, symbols), "export")
    add(entry_starts(text), "entry")

    stats = discover(text, starts)
    return starts, stats


def discover(text: Text, starts: dict[int, set[str]]) -> dict:
    """Follow the code from ``starts``, adding what it finds, until no start is added.

    Updates ``starts`` in place and returns the run statistics.
    """
    walker = Walker(text)
    passes = 0
    while passes < MAX_PASSES:
        passes += 1
        known = set(starts)
        order = sorted(known)
        walker.found = {}
        walker.unresolved_tables = 0
        walker.epilogue_targets = set()
        for i, start in enumerate(order):
            limit = order[i + 1] if i + 1 < len(order) else text.code_end
            walker.walk(start, limit, known)
        for target in walker.epilogue_targets:
            if cannot_fall_into(text, walker.pool, target):
                walker.found.setdefault(target, set()).add("tail")
        before = sum(len(v) for v in starts.values())
        for addr, kinds in walker.found.items():
            starts.setdefault(addr, set()).update(kinds)
        if set(starts) == known and sum(len(v) for v in starts.values()) == before:
            break
    return {
        "passes": passes,
        "unresolved_jump_tables": walker.unresolved_tables,
        "pool_words": len(walker.pool),
        "plt_start": text.code_end,
    }


def ordered(kinds: set[str]) -> str:
    return ",".join(k for k in EVIDENCE if k in kinds)


def write_tsv(starts: dict[int, set[str]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["addr\tevidence"]
    lines += [f"{addr:08x}\t{ordered(starts[addr])}" for addr in sorted(starts)]
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("\n".join(lines) + "\n")
    tmp.replace(path)


def read_tsv(path: Path) -> dict[int, set[str]]:
    """The inverse of :func:`write_tsv`."""
    out = {}
    with open(path) as f:
        header = f.readline().rstrip("\n").split("\t")
        if header != ["addr", "evidence"]:
            raise StartsError(f"{path}: unexpected header {header}")
        for line in f:
            addr, evidence = line.rstrip("\n").split("\t")
            out[int(addr, 16)] = set(evidence.split(","))
    return out


def summary(starts: dict[int, set[str]], stats: dict) -> str:
    per = Counter(k for kinds in starts.values() for k in kinds)
    only = Counter(next(iter(kinds)) for kinds in starts.values() if len(kinds) == 1)
    lines = [f"starts: {len(starts)} ({stats['passes']} passes; PLT at "
             f"0x{stats['plt_start']:08x}; {stats['pool_words']} pool words; "
             f"{stats['unresolved_jump_tables']} unresolved jump tables)"]
    for kind in EVIDENCE:
        lines.append(f"  {kind:<7}{per[kind]:>7}  only {only[kind]:>6}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--nso", type=Path, default=DEFAULT_NSO, help="the executable")
    ap.add_argument("-o", "--out", type=Path, default=DEFAULT_OUT, help="output TSV")
    args = ap.parse_args(argv)
    if not args.nso.exists():
        print(f"error: NSO not found: {args.nso}", file=sys.stderr)
        return 2
    try:
        starts, stats = collect(Image.from_nso(args.nso))
    except (StartsError, gotmap.GotError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    write_tsv(starts, args.out)
    print(summary(starts, stats))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
