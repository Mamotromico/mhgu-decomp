"""The byte gate: compile one function and compare it to the original bytes.

The gate is the only authority for a match (AGENTS.md, hard rule 5). It is link-free: it
compiles one translation unit to an object and compares the one function against the
reference ``.text`` at its ledger address, so a match never depends on the whole tree
building. Verdicts are printed and optionally reported as JSON; they are never stored
(``docs/ledger.md`` → *State*).

Pipeline
--------
1. Take the source file and the function's address: given, or read from a
   ``func_<addr>.cpp`` file name (``wip/<module>/func_<addr>.cpp``, ``docs/workflow.md``).
2. Look up the ledger entry at that address. Only ``addr``, ``kind``, ``name`` and
   ``size`` are read.
3. Compile the file with the pinned toolchain (``config/toolchain.json``) and
   ``-ffunction-sections``, and extract the function (by its ledger name, or the object's
   only function) and the relocations against its own section.
4. Resolve the relocations (below) and compare exactly the function's verified extent
   against the reference ``.text`` (``refcache.py``, a slice of the NSO).

Extent
------
The ledger ``size`` is a partition: the bytes up to the next entry. It over-covers any
function followed by a region the inventory missed, so it is only an upper bound
(``docs/ledger.md`` → *Size and extent*). The gate compares the verified extent: the
inventory's instruction span plus every literal-pool word those instructions load,
validated by ``refimage.function_extent``. ``--body N`` overrides it. A missing or
inconsistent extent fails closed, and a candidate of any other length is rejected: a
matching prefix is never enough.

Relocations
-----------
An unlinked branch encodes a placeholder (``0xEAFFFFFE`` for ``b``, ``0xEBFFFFFE`` for
``bl``); only the relocation names the callee. The gate patches each site with the word
the linker would have written, from the callee's original address, then compares bytes
exactly. A wrong callee resolves to a different word and still fails.

* **Branch/call** (``R_ARM_CALL``, ``R_ARM_JUMP24``, …): the callee's ledger address or,
  for an import, its 12-byte PLT stub in ``.text`` (``gotmap.py``).
* **Literal pool** (``R_ARM_GOT_PREL``): ``GOT(symbol) + addend − P``, the slot taken from
  the GOT map (an import's slot, or an internal object's slot named by the address it
  holds).

Anything else (a jump table, an unknown symbol, a symbol with no slot) is reported as
``unverified-reloc`` and never matches, even when the raw bytes agree.

Usage::

    tools/ledger/bytegate.py SOURCE [ADDR] [options]

Options:
    --ledger FILE        ledger (default config/main/ledger.tsv)
    --inventory FILE     Ghidra inventory for the extent (default baserom/work/inventory/inventory.tsv)
    --body N             verified extent in bytes; overrides the inventory
    --build-config FILE  build layout incl. include dirs (default config/build.json)
    --ref-cache DIR      cached reference .text (default baserom/work/bytegate/refcache)
    --refresh-ref        rebuild the reference cache from the NSO before gating
    --nso FILE           the game's NSO (default baserom/main.nso)
    --show               print the full word diff on mismatch
    --no-color           disable ANSI colour (also honours NO_COLOR and non-TTY output)
    --report FILE        write the JSON result (see gate_result); a mismatch report also
                         carries a decoded "disasm" block

Exit codes:
    0  match
    1  mismatch (compiled cleanly, bytes differ, or the extent cannot be verified)
    2  usage/config error (no entry, no source, bad ELF, clang missing)
    3  compilation failed
"""

from __future__ import annotations

import argparse
import bisect
import json
import os
import struct
import subprocess
import sys
from pathlib import Path

from ledgerlib import ADDRESSED_KINDS, read_entries
import disasm
import gotmap
import refcache
import refimage

REPO = Path(__file__).resolve().parents[2]
DEFAULT_LEDGER = REPO / "config" / "main" / "ledger.tsv"
DEFAULT_INVENTORY = REPO / "baserom" / "work" / "inventory" / "inventory.tsv"
DEFAULT_TOOLCHAIN = REPO / "config" / "toolchain.json"
DEFAULT_BUILD_CONFIG = REPO / "config" / "build.json"

# The only ledger columns the gate reads.
GATE_COLUMNS = ("addr", "kind", "name", "size")
# Addressed entries that are objects rather than code.
OBJECT_KINDS = tuple(k for k in ADDRESSED_KINDS if k != "function")
DEFAULT_STUB_CACHE = gotmap.DEFAULT_CACHE

# The comparison-rule version, echoed into every ``--report`` so a stored result can say
# which rule judged it. Bump when what counts as a divergence changes (v3 resolved
# branch/call relocations, v4 added literal-pool/GOT resolution).
GATE_VERSION = "bytegate/v4"


def include_dirs(build_config: Path) -> list[str]:
    """Include dirs from the shared build layout, so the gate and the build agree."""
    if not build_config.exists():
        return []
    raw = json.loads(build_config.read_text())
    return [f"-I{(REPO / d).resolve()}" for d in raw.get("include_dirs", [])]

_COLORS = {
    "GREEN": "\033[32m",
    "RED": "\033[31m",
    "YELLOW": "\033[33m",
    "DIM": "\033[2m",
    "BOLD": "\033[1m",
    "RESET": "\033[0m",
}
GREEN, RED, YELLOW, DIM, BOLD, RESET = _COLORS.values()


def should_color(no_color: bool, stream, env) -> bool:
    """Whether to emit ANSI colour: off for ``--no-color``, ``NO_COLOR``, or a non-TTY."""
    if no_color or "NO_COLOR" in env:
        return False
    return bool(getattr(stream, "isatty", lambda: False)())


def set_color(enabled: bool) -> None:
    """Enable/disable the module-level ANSI codes (called once from ``main``)."""
    global GREEN, RED, YELLOW, DIM, BOLD, RESET
    vals = _COLORS if enabled else {k: "" for k in _COLORS}
    GREEN, RED, YELLOW, DIM, BOLD, RESET = (vals[k] for k in _COLORS)


# --- ELF32 (ARM) ----------------------------------------------------------------------

class ElfError(Exception):
    pass


def _elf32(path: Path) -> tuple[bytes, list[dict], list[dict], dict[int, list[dict]]]:
    """Return (data, sections, symbols, symtabs) for a little-endian ELF32 object.

    ``symbols`` is every symbol flattened (the function lookup); ``symtabs`` keys a symbol-table
    section index to that table's own symbol list, which is what a relocation section's
    ``sh_link`` points at.
    """
    data = path.read_bytes()
    if data[:4] != b"\x7fELF" or data[4] != 1 or data[5] != 1:
        raise ElfError("not a little-endian ELF32 file")
    e_shoff = struct.unpack_from("<I", data, 0x20)[0]
    e_shentsize = struct.unpack_from("<H", data, 0x2E)[0]
    e_shnum = struct.unpack_from("<H", data, 0x30)[0]
    e_shstrndx = struct.unpack_from("<H", data, 0x32)[0]

    def sh(i: int) -> dict:
        base = e_shoff + i * e_shentsize
        name, typ, flags, addr, off, size, link, info, align, entsize = \
            struct.unpack_from("<IIIIIIIIII", data, base)
        return {"index": i, "name_off": name, "type": typ, "flags": flags, "addr": addr,
                "offset": off, "size": size, "link": link, "info": info,
                "align": align, "entsize": entsize}

    sections = [sh(i) for i in range(e_shnum)]
    strtab = sections[e_shstrndx]
    strings = data[strtab["offset"]:strtab["offset"] + strtab["size"]]

    def name_at(off: int) -> str:
        end = strings.index(b"\x00", off)
        return strings[off:end].decode("utf-8", "replace")

    for s in sections:
        s["name"] = name_at(s["name_off"])

    symbols: list[dict] = []
    symtabs: dict[int, list[dict]] = {}
    for s in sections:
        if s["type"] != 2:  # SHT_SYMTAB
            continue
        symstr = sections[s["link"]]
        symdata = data[symstr["offset"]:symstr["offset"] + symstr["size"]]
        table: list[dict] = []
        for o in range(0, s["size"], 16):
            n, val, sz, info, _other, shndx = struct.unpack_from("<IIIBBH", data,
                                                                 s["offset"] + o)
            entry = {
                "name": name_at_bytes(symdata, n),
                "value": val, "size": sz, "info": info, "shndx": shndx,
                "type": info & 0xF, "bind": info >> 4,
            }
            table.append(entry)
            symbols.append(entry)
        symtabs[s["index"]] = table
    return data, sections, symbols, symtabs


def name_at_bytes(blob: bytes, off: int) -> str:
    end = blob.index(b"\x00", off)
    return blob[off:end].decode("utf-8", "replace")


def extract_function(obj: Path, names: list[str]) -> tuple[bytes, str, list[dict]]:
    """Return (bytes, symbol name, relocations) for the object's one function.

    ``names`` are candidate identities (the ledger name); they pick the function out of a
    multi-function object. ``relocations`` are the ones applied to the function's own
    section (see :func:`function_relocations`). Raises if zero or an unidentifiable plurality
    of functions is found.
    """
    data, sections, symbols, symtabs = _elf32(obj)
    funcs = [s for s in symbols
             if s["type"] == 2 and s["shndx"] not in (0, 0xFFF1, 0xFFF2)]
    if not funcs:
        raise ElfError(f"{obj}: no defined function symbol")
    if len(funcs) > 1:
        chosen = [s for s in funcs if s["name"] in names]
        if len(chosen) != 1:
            listing = ", ".join(s["name"] for s in funcs)
            raise ElfError(f"{obj}: {len(funcs)} function symbols ({listing}); "
                           f"cannot identify one — one function per file expected")
        func = chosen[0]
    else:
        func = funcs[0]

    sec = sections[func["shndx"]]
    code = data[sec["offset"]:sec["offset"] + sec["size"]]
    return code, func["name"], function_relocations(data, sections, symtabs, sec)


# --- relocations ----------------------------------------------------------------------

# The A32 branch/call relocation types. ``R_ARM_PC24``/``R_ARM_PLT32`` are the older
# spellings of the same encodings as ``R_ARM_JUMP24``/``R_ARM_CALL``; clang emits the latter.
BRANCH_RELOCS = {1: "R_ARM_PC24", 27: "R_ARM_PLT32", 28: "R_ARM_CALL", 29: "R_ARM_JUMP24"}

# Literal-pool relocations: the word names a GOT slot, and the linker writes
# ``GOT(symbol) + addend - P`` where the addend is the object's in-place word.
POOL_RELOCS = {96: "R_ARM_GOT_PREL"}


def function_relocations(data: bytes, sections: list[dict], symtabs: dict[int, list[dict]],
                         sec: dict) -> list[dict]:
    """The relocations applied to ``sec`` (the function's own section), in offset order.

    Only relocations that patch *this* section count. The ``.ARM.exidx`` entry of every
    function in this image carries an ``R_ARM_PREL31`` against the exidx section, so it is
    excluded by construction rather than by type. Each entry is
    ``{offset, type, symbol, addend}``.
    """
    out: list[dict] = []
    for s in sections:
        if s["type"] not in (4, 9) or s["info"] != sec["index"]:  # SHT_RELA / SHT_REL
            continue
        table = symtabs.get(s["link"], [])
        entsize = s["entsize"] or (8 if s["type"] == 9 else 12)
        for o in range(0, s["size"], entsize):
            r_off, r_info = struct.unpack_from("<II", data, s["offset"] + o)
            addend = (struct.unpack_from("<i", data, s["offset"] + o + 8)[0]
                      if entsize >= 12 else 0)
            idx = r_info >> 8
            out.append({
                "offset": r_off, "type": r_info & 0xFF,
                "symbol": table[idx]["name"] if idx < len(table) else "",
                "addend": addend,
            })
    out.sort(key=lambda r: r["offset"])
    return out


def ledger_addresses(entries: list[dict]) -> dict[str, int]:
    """Symbol name -> image address for every addressed ledger entry.

    Ledger addresses are unique, so this is a bijection and a symbol's identity is its name;
    aliases cannot collide. Externals have no address and are deliberately absent — their
    calls resolve through a PLT stub instead (see :func:`branch_addresses`).
    """
    return {e["name"]: int(e["addr"], 16) for e in entries if e["addr"]}


def branch_addresses(relocs: list[dict], entries: list[dict], nso: Path,
                     stub_cache: Path | None, ledger: dict[str, int] | None = None
                     ) -> tuple[dict[str, int], int]:
    """Symbol -> address for branch resolution, and how many sites used a PLT stub.

    The ledger names every defined function. An import has no ledger address, but the image
    calls it through a 12-byte PLT stub in ``.text``; ``gotmap`` recovers import -> stub from
    the stub's own code and the GOT relocations. Ledger names win on any collision, and an
    unavailable stub map is a warning (the site then stays ``unverified-reloc``, as before).
    ``ledger`` is :func:`ledger_addresses` precomputed, for callers that gate many functions.
    """
    if ledger is None:
        ledger = ledger_addresses(entries)
    stubs: dict[str, int] = {}
    if any(r["symbol"] not in ledger for r in relocs):
        try:
            stubs = gotmap.symbol_stubs(nso, stub_cache)
        except (gotmap.GotError, OSError, ValueError) as e:
            print(f"warning: PLT stub map unavailable ({e}); import calls stay unverified",
                  file=sys.stderr)
    via_stub = sum(1 for r in relocs
                   if r["symbol"] in stubs and r["symbol"] not in ledger)
    return {**stubs, **ledger}, via_stub


def resolve_branches(cand: bytes, relocs: list[dict], insn_base: int,
                     addresses: dict[str, int]) -> tuple[bytes, list[tuple[int, str]]]:
    """Rewrite branch/call immediates to the value the linker would have produced.

    The unresolved object carries this image's defining fact: an unlinked branch encodes the
    target-independent placeholder ``0xEAFFFFFE``/``0xEBFFFFFE``, so only the relocation names
    the callee. Patching the site with the callee's *original* address restores the exact byte
    comparison — a wrong callee resolves to a different immediate and still fails.

    Returns ``(patched, unresolved)``; each unresolved item is ``(offset, reason)``. The caller
    must fail closed on a non-empty list: an unverified site means the comparison cannot be
    trusted, not that the code is wrong.
    """
    buf = bytearray(cand)
    unresolved: list[tuple[int, str]] = []
    for r in relocs:
        off = r["offset"]
        site = f"+0x{off:x}"
        name = BRANCH_RELOCS.get(r["type"])
        if name is None:
            unresolved.append((off, f"{site}: relocation type {r['type']} is not a verified "
                                    f"branch/call"))
            continue
        target = addresses.get(r["symbol"])
        if target is None:
            unresolved.append((off, f"{site}: {r['symbol'] or '<no symbol>'} has no ledger "
                                    f"address"))
            continue
        if off % 4 or off + 4 > len(buf):
            unresolved.append((off, f"{site}: not an aligned instruction inside the body"))
            continue
        word = struct.unpack_from("<I", buf, off)[0]
        if (word >> 25) & 0x7 != 0b101 or (word >> 28) == 0xF:
            unresolved.append((off, f"{site}: {name} but the word is not an A32 branch"))
            continue
        delta = target + r["addend"] - (insn_base + off + 8)
        if delta % 4 or not (-(1 << 25) <= delta < (1 << 25)):
            unresolved.append((off, f"{site}: target {target:08x} is out of branch range"))
            continue
        struct.pack_into("<I", buf, off, (word & 0xFF000000) | ((delta >> 2) & 0xFFFFFF))
    return bytes(buf), unresolved


def resolve_pools(cand: bytes, relocs: list[dict], insn_base: int,
                  slots: dict[str, int]) -> tuple[bytes, list[tuple[int, str]]]:
    """Rewrite literal-pool words to the value the linker would have produced.

    For ``R_ARM_GOT_PREL`` the in-place word is the *addend* ``A``; the linked value is
    ``GOT(symbol) + A - P``, with ``P`` the word's address in the original. ``slots`` maps a
    symbol to the slot the original assigned it (an import from the relocation table, an
    internal object from the slot contents), so a wrong symbol resolves to a different slot
    and still fails the byte comparison.
    """
    buf = bytearray(cand)
    unresolved: list[tuple[int, str]] = []
    for r in relocs:
        off = r["offset"]
        site = f"+0x{off:x}"
        slot = slots.get(r["symbol"])
        if slot is None:
            unresolved.append((off, f"{site}: {r['symbol'] or '<no symbol>'} has no GOT slot"))
            continue
        if off % 4 or off + 4 > len(buf):
            unresolved.append((off, f"{site}: not an aligned word inside the body"))
            continue
        addend = struct.unpack_from("<I", buf, off)[0]
        word = (slot + addend - (insn_base + off)) & 0xFFFFFFFF
        struct.pack_into("<I", buf, off, word)
    return bytes(buf), unresolved


def resolve_relocations(cand: bytes, relocs: list[dict], insn_base: int,
                        addresses: dict[str, int], slots: dict[str, int]
                        ) -> tuple[bytes, list[tuple[int, str]]]:
    """Resolve every relocation the gate understands; anything else fails closed."""
    patched, unresolved = cand, []
    branches = [r for r in relocs if r["type"] in BRANCH_RELOCS]
    pools = [r for r in relocs if r["type"] in POOL_RELOCS]
    for r in relocs:
        if r["type"] not in BRANCH_RELOCS and r["type"] not in POOL_RELOCS:
            unresolved.append((r["offset"], f"+0x{r['offset']:x}: relocation type {r['type']} "
                                              f"is not verified"))
    if branches:
        patched, problems = resolve_branches(patched, branches, insn_base, addresses)
        unresolved += problems
    if pools:
        patched, problems = resolve_pools(patched, pools, insn_base, slots)
        unresolved += problems
    return patched, unresolved


def pool_slots(entries: list[dict], payload: dict) -> dict[str, int]:
    """``symbol -> GOT slot`` for literal-pool resolution.

    Two sources, because the image has two kinds of slot: an **import** is named by the
    dynamic relocation that fills it, while an **internal** object is resolved by the static
    link and is therefore named by nothing — but its slot *holds its address*, so the address
    names it as ``D_<addr>``. The ledger defines which addresses are objects (``data``,
    ``vtable``, ``typeinfo``), so only those are offered; anything else stays unresolvable
    and fails closed.
    """
    out: dict[str, int] = {}
    named: set[int] = set()
    for slot_hex, info in payload.get("slots", {}).items():
        slot = int(slot_hex, 16)
        named.add(slot)
        if info.get("symbol"):
            out[info["symbol"]] = slot
    blocks = sorted((int(e["addr"], 16), int(e["addr"], 16) + int(e["size"]))
                    for e in entries if e["kind"] in OBJECT_KINDS and e["addr"])
    starts = [lo for lo, _hi in blocks]
    for slot_hex, value in payload.get("values", {}).items():
        slot = int(slot_hex, 16)
        if slot in named:
            continue
        i = bisect.bisect_right(starts, value) - 1
        if i >= 0 and blocks[i][0] <= value < blocks[i][1]:
            out.setdefault(f"D_{value:08x}", slot)
    return out


# --- source address and extent --------------------------------------------------------

def address_from_source(src: Path) -> str | None:
    """The address in a ``func_<8hex>.cpp`` file name, or ``None``."""
    stem = src.stem
    if stem.startswith("func_") and len(stem) == 13:
        tail = stem[5:].lower()
        if all(c in "0123456789abcdef" for c in tail):
            return tail
    return None


def inventory_spans(inventory: Path) -> dict[str, int]:
    """``addr -> instruction span`` for every function in the Ghidra inventory."""
    spans: dict[str, int] = {}
    with Path(inventory).open() as f:
        header = f.readline().rstrip("\n").split("\t")
        addr, kind, size = header.index("addr"), header.index("kind"), header.index("size")
        for line in f:
            row = line.rstrip("\n").split("\t")
            if row[kind] == "function":
                spans[row[addr]] = int(row[size])
    return spans


def verified_extent(text: bytes, addr: str, partition: int, spans: dict[str, int]) -> int:
    """The function's instruction-plus-pool extent; raises ``ValueError`` with the reason."""
    span = spans.get(addr)
    if span is None:
        raise ValueError(f"no function at {addr} in the inventory")
    return refimage.function_extent(refimage.body_of(text, addr, span), partition)


# --- compile and gate -----------------------------------------------------------------

class CompileError(Exception):
    """clang ran and failed; ``rc`` is its exit code, ``output`` what it printed."""

    def __init__(self, rc: int, output: str = ""):
        super().__init__(f"compilation failed (clang exit {rc})")
        self.rc, self.output = rc, output


def compile_command(src: Path, obj: Path, toolchain: dict, build_config: Path) -> list[str]:
    """The pinned compile of one file to an object, with one section per function."""
    cflags = (list(toolchain["cflags"]) + list(toolchain.get("section_flags", []))
              + include_dirs(build_config))
    return [toolchain.get("clang", "clang"), *cflags, "-c", str(src), "-o", str(obj)]


def compile_source(src: Path, obj: Path, toolchain: dict, build_config: Path,
                   capture: bool = False) -> None:
    """Compile ``src`` to ``obj``. Raises ``FileNotFoundError`` without clang and
    :class:`CompileError` on a failed compile (its output kept when ``capture``)."""
    obj.parent.mkdir(parents=True, exist_ok=True)
    run = subprocess.run(compile_command(src, obj, toolchain, build_config),
                         capture_output=capture, text=True)
    if run.returncode:
        raise CompileError(run.returncode, (run.stdout or "") + (run.stderr or ""))


def defined_functions(obj: Path) -> list[str]:
    """The names of the functions ``obj`` defines, in symbol-table order."""
    _data, _sections, symbols, _symtabs = _elf32(obj)
    return [s["name"] for s in symbols
            if s["type"] == 2 and s["shndx"] not in (0, 0xFFF1, 0xFFF2)]


class GateContext:
    """What every gate run shares: the ledger, the reference ``.text`` and the maps.

    Built once and reused, so gating many functions reads each input once.
    """

    def __init__(self, entries: list[dict], text: bytes, nso: Path,
                 stub_cache: Path | None, spans: dict[str, int] | None = None):
        self.entries, self.text, self.nso, self.stub_cache = entries, text, nso, stub_cache
        self.spans = spans
        self.by_addr = {e["addr"]: e for e in entries if e["addr"]}
        self.by_name = {e["name"]: e for e in entries if e["addr"]}
        self.ledger = ledger_addresses(entries)
        self._slots: dict[str, int] | None = None
        self._slot_error: str | None = None

    def slots(self) -> dict[str, int]:
        """The GOT slot map, loaded on first use; empty (with a warning) if unavailable."""
        if self._slots is None:
            try:
                self._slots = pool_slots(self.entries,
                                         gotmap.load_or_build(self.nso, self.stub_cache))
            except (gotmap.GotError, OSError, ValueError) as e:
                self._slots, self._slot_error = {}, str(e)
                print(f"warning: GOT map unavailable ({e}); pool words stay unverified",
                      file=sys.stderr)
        return self._slots

    def extent(self, entry: dict) -> int:
        """The verified extent of ``entry``; raises ``ValueError`` with the reason."""
        if self.spans is None:
            raise ValueError("no inventory was loaded")
        return verified_extent(self.text, entry["addr"], int(entry["size"]), self.spans)


def gate_function(obj: Path, entry: dict, ctx: GateContext, body: int | None) -> dict:
    """Gate the function ``entry`` names in the compiled ``obj``. Raises :class:`ElfError`.

    Returns the verdict and what explains it: ``ok``, ``status``, ``cand`` (the compiled
    bytes), ``patched`` (relocations resolved), ``ref``, ``sym``, ``relocs``,
    ``unresolved``, ``via_stub`` and ``via_pool``. ``body`` is the verified extent, or
    ``None`` to fail closed.
    """
    cand, sym, relocs = extract_function(obj, [entry["name"]])
    addr = entry["addr"]
    patched, unresolved, via_stub, via_pool = cand, [], 0, 0
    if relocs:
        addresses, via_stub = branch_addresses(relocs, ctx.entries, ctx.nso, ctx.stub_cache,
                                               ledger=ctx.ledger)
        slots = ctx.slots() if any(r["type"] in POOL_RELOCS for r in relocs) else {}
        via_pool = sum(1 for r in relocs if r["type"] in POOL_RELOCS and r["symbol"] in slots)
        patched, unresolved = resolve_relocations(cand, relocs, int(addr, 16),
                                                  addresses, slots)
    off = int(addr, 16) - refimage.BASE_ADDR
    ok, ref, status = compare_body(patched, ctx.text, off, int(entry["size"]), body)
    ok, status = refuse_unverified(ok, status, patched, ref, unresolved)
    return {"ok": ok, "status": status, "cand": cand, "patched": patched, "ref": ref,
            "sym": sym, "relocs": relocs, "unresolved": unresolved,
            "via_stub": via_stub, "via_pool": via_pool}


# --- diff -----------------------------------------------------------------------------

def print_diff(cand: bytes, ref: bytes, show: bool) -> None:
    n = max(len(cand), len(ref))
    print(f"    compiled {len(cand)} B, original {len(ref)} B")
    bad = [i for i in range(min(len(cand), len(ref))) if cand[i] != ref[i]]
    print(f"    {len(bad)} differing byte(s)"
          + (f"; first at +0x{bad[0]:x}" if bad else ""))
    if not show:
        return
    words = (n + 3) // 4
    for w in range(words):
        a = cand[4 * w:4 * w + 4]
        b = ref[4 * w:4 * w + 4]
        mark = "  " if a == b else "! "
        col = RESET if a == b else RED
        print(f"    {col}{mark}+0x{4*w:04x}  got {a.hex(' '):11}  want {b.hex(' '):11}{RESET}")


DIFF_WORD_LIMIT = 16


def diff_words(cand: bytes, ref: bytes, limit: int = DIFF_WORD_LIMIT) -> list[dict]:
    """The differing 4-byte words over the compared span, aligned to A32 words.

    Each entry is ``{"offset": <byte offset>, "got": <candidate hex>, "want": <reference hex>}``.
    A32 is fixed-width, so a divergence is normally one whole instruction: this turns the gate's
    opaque byte count (``3 differing byte(s); first at +0x0``) into the exact instruction pair a
    contributor can act on. Bounded to ``limit`` words so a wildly different body
    cannot bloat the report; a candidate whose length differs still yields words up to the shorter
    span.
    """
    span = min(len(cand), len(ref))
    out: list[dict] = []
    for off in range(0, span, 4):
        a, b = cand[off:off + 4], ref[off:off + 4]
        if a != b:
            out.append({"offset": off, "got": a.hex(), "want": b.hex()})
            if len(out) >= limit:
                break
    return out


# --- the comparison rule --------------------------------------------------------------

def compare_body(cand: bytes, block: bytes, off: int, partition: int,
                 body: int | None) -> tuple[bool, bytes, str]:
    """Compare exactly ``body`` reference bytes; return ``(ok, ref, status)``.

    ``body`` is the authoritative instruction-plus-pool extent. The ledger partition and
    reference block are bounds, never comparison lengths. A missing or inconsistent extent
    fails closed rather than accepting a candidate-sized prefix.

    Status values:

    * ``match``          — the complete body matches;
    * ``missing-body``   — no authoritative extent was supplied;
    * ``invalid-extent`` — the extent is outside the partition or reference block;
    * ``empty-body``     — the object defined a zero-length function;
    * ``body-length``    — the compiled length differs from the authoritative extent;
    * ``mismatch``       — the lengths agree but the bytes differ.
    """
    if body is None:
        return False, b"", "missing-body"
    ref = block[off:off + body] if off >= 0 and body > 0 else b""
    if body <= 0 or body > partition or off < 0 or off + body > len(block):
        return False, ref, "invalid-extent"
    if not cand:
        return False, ref, "empty-body"
    if len(cand) != body:
        return False, ref, "body-length"
    return (cand == ref), ref, ("match" if cand == ref else "mismatch")


def refuse_unverified(ok: bool, status: str, cand: bytes, ref: bytes,
                      unresolved: list[tuple[int, str]]) -> tuple[bool, str]:
    """Apply the fail-closed rule for relocation sites the gate could not verify.

    An unverified site makes the comparison untrustworthy: a match is refused, and so is a
    mismatch whose every differing word is an unverified site (the code may be right; the
    gate cannot tell). A mismatch elsewhere, or a length mismatch, keeps its own status.
    """
    if not unresolved or status == "body-length":
        return ok, status
    unverified = {site for site, _why in unresolved}
    diverging = {w["offset"] for w in diff_words(cand, ref, limit=len(cand) // 4 + 1)}
    if ok or diverging <= unverified:
        return False, "unverified-reloc"
    return ok, status


def attach_disasm(result: dict, cand: bytes, ref: bytes) -> None:
    """Best-effort A32 decode of both compared bodies, added to a mismatch report.

    Adds a ``disasm`` block: each diff site's instructions decoded
    (``sites[off] = {"got", "want"}``) plus a per-side body structure summary (instruction
    and branch counts, branch list, pool-load count). The verdict never depends on it: a
    missing decoder yields ``{"available": false}`` and the hex diff words remain.
    """
    try:
        result["disasm"] = disasm.compare(cand, ref,
                                          [w["offset"] for w in result["diff_words"]])
    except Exception as e:  # decoration must never fail the gate
        result["disasm"] = {"available": False, "reason": f"{type(e).__name__}: {e}"}


def gate_result(source: str, addr: str, name: str, cand: bytes, ref: bytes, ok: bool,
                status: str, body: int | None, partition: int,
                has_reloc: bool, relocs: dict | None = None) -> dict:
    """The machine-readable result of one gate run.

    Pure, so it is unit-tested and stable: ``diff_count`` is the divergence count over the
    compared span, and ``body`` is the verified extent. ``diff_words`` carries the differing
    instructions themselves (see :func:`diff_words`) so a caller can act on a mismatch without
    re-deriving the comparison. ``gate_version`` is the comparison-rule version that judged it
    (see :data:`GATE_VERSION`), and ``relocs`` the counts and reasons behind it.
    """
    span = min(len(cand), len(ref))
    diff_count = sum(1 for i in range(span) if cand[i] != ref[i])
    first_diff = next((i for i in range(span) if cand[i] != ref[i]), None)
    return {
        "source": source, "addr": addr, "name": name,
        "ok": ok, "status": status,
        "body": body, "partition": partition,
        "cand_len": len(cand), "ref_len": len(ref),
        "diff_count": diff_count, "first_diff": first_diff,
        "diff_words": diff_words(cand, ref),
        "has_reloc": has_reloc,
        "gate_version": GATE_VERSION,
        "relocs": relocs or {"total": 0, "unresolved": []},
    }


def print_status(status: str, cand_len: int, partition: int,
                 body: int | None) -> None:
    """Explain a non-plain-mismatch status on its own line."""
    if status == "missing-body":
        print(f"  {RED}reason: no verified instruction-plus-pool extent (see the warning "
              f"above); refusing to compare a candidate-sized prefix{RESET}")
    elif status == "invalid-extent":
        print(f"  {RED}reason: extent {body} B is outside the {partition} B partition or "
              f"the reference block{RESET}")
    elif status == "empty-body":
        print(f"  {RED}reason: compiled function is empty (0 B); the ledger entry is "
              f"{partition} B{RESET}")
    elif status == "body-length":
        print(f"  {RED}reason: compiled body {cand_len} B != verified extent {body} B{RESET}")
    elif status == "unverified-reloc":
        print(f"  {RED}reason: a relocation site could not be verified (see the list "
              f"above); refusing to claim a match{RESET}")


# --- main -----------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", type=Path, help="the .cpp file defining the function")
    ap.add_argument("addr", nargs="?", default=None,
                    help="the function's address (default: from a func_<addr>.cpp name)")
    ap.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    ap.add_argument("--inventory", type=Path, default=DEFAULT_INVENTORY,
                    help="Ghidra inventory supplying the instruction span")
    ap.add_argument("--body", type=int, default=None,
                    help="verified extent in bytes; overrides the inventory")
    ap.add_argument("--ref-cache", type=Path, default=refcache.DEFAULT_CACHE_DIR,
                    help="cached reference .text (default under baserom/work; built "
                         "from the NSO on first use)")
    ap.add_argument("--refresh-ref", action="store_true",
                    help="rebuild the reference cache from the NSO before gating")
    ap.add_argument("--nso", type=Path, default=REPO / "baserom" / "main.nso")
    ap.add_argument("--toolchain", type=Path, default=DEFAULT_TOOLCHAIN)
    ap.add_argument("--build-config", type=Path, default=DEFAULT_BUILD_CONFIG)
    ap.add_argument("--build-dir", type=Path, default=REPO / "baserom" / "work" / "bytegate")
    ap.add_argument("--stub-cache", type=Path, default=DEFAULT_STUB_CACHE,
                    help="cached GOT/PLT map (default under baserom/work; built on first use)")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--no-color", action="store_true",
                    help="disable ANSI colour (also honours NO_COLOR and non-TTY output)")
    ap.add_argument("--report", type=Path, default=None,
                    help="write a machine-readable JSON result (see gate_result) here")
    args = ap.parse_args(argv)

    set_color(should_color(args.no_color, sys.stdout, os.environ))

    src = args.source
    if not src.is_file():
        print(f"error: no source at {src}", file=sys.stderr)
        return 2
    raw_addr = args.addr or address_from_source(src)
    if raw_addr is None:
        print(f"error: give the function's address; {src.name} is not func_<addr>.cpp",
              file=sys.stderr)
        return 2
    addr = raw_addr.lower().removeprefix("0x").zfill(8)

    entries = read_entries(args.ledger, columns=GATE_COLUMNS)
    entry = next((e for e in entries if e["addr"] == addr), None)
    if entry is None:
        print(f"error: no ledger entry at {addr}", file=sys.stderr)
        return 2
    if entry["kind"] != "function":
        print(f"error: {addr} is kind {entry['kind']!r}, not a function", file=sys.stderr)
        return 2
    size = int(entry["size"])

    try:
        ref_path = refcache.load_or_build(args.nso, args.ref_cache, refresh=args.refresh_ref)
    except refcache.RefError as e:
        print(f"error: could not read the reference .text from {args.nso}: {e}",
              file=sys.stderr)
        return 2
    spans = None
    if args.body is None:
        try:
            spans = inventory_spans(args.inventory)
        except (OSError, ValueError) as e:
            print(f"warning: cannot read the inventory {args.inventory}: {e}",
                  file=sys.stderr)
    ctx = GateContext(entries, ref_path.read_bytes(), args.nso, args.stub_cache, spans)

    body = args.body
    if body is None:
        try:
            body = ctx.extent(entry)
        except ValueError as e:
            print(f"warning: no verified extent: {e}", file=sys.stderr)

    tc = json.loads(args.toolchain.read_text())
    if not args.build_config.exists():
        print(f"warning: build config {args.build_config} not found — compiling with no "
              f"include dirs", file=sys.stderr)
    obj = args.build_dir / f"{src.stem}.{addr}.o"
    print(f"compile: {' '.join(compile_command(src, obj, tc, args.build_config))}")
    try:
        compile_source(src, obj, tc, args.build_config)
    except FileNotFoundError:
        print(f"error: clang not found ({tc.get('clang', 'clang')}); run inside the "
              f"devcontainer", file=sys.stderr)
        return 2
    except CompileError as e:
        print(f"error: {e}; see the compiler output above", file=sys.stderr)
        return 3

    try:
        g = gate_function(obj, entry, ctx, body)
    except ElfError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    ok, status, cand, patched, ref = g["ok"], g["status"], g["cand"], g["patched"], g["ref"]
    relocs, unresolved = g["relocs"], g["unresolved"]

    print(f"function: {entry['name']}  (object symbol {g['sym']})")
    if relocs:
        resolved = len(relocs) - len(unresolved)
        via = ""
        if g["via_stub"]:
            via += f", {g['via_stub']} via PLT stub"
        if g["via_pool"]:
            via += f", {g['via_pool']} via GOT slot"
        if unresolved:
            print(f"  {YELLOW}relocations: {resolved}/{len(relocs)} resolved{via} — "
                  f"{len(unresolved)} cannot be verified{RESET}")
            for _off, why in unresolved:
                print(f"    {YELLOW}{why}{RESET}")
        else:
            print(f"  {DIM}relocations: {resolved}/{len(relocs)} resolved "
                  f"(branch/call{via}){RESET}")

    if args.report is not None:
        result = gate_result(str(src), addr, entry["name"], patched, ref, ok, status,
                             body, size, bool(relocs),
                             {"total": len(relocs), "via_stub": g["via_stub"],
                              "via_pool": g["via_pool"],
                              "unresolved": [why for _off, why in unresolved]})
        if not ok:
            attach_disasm(result, patched, ref)
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")

    print()
    if ok:
        print(f"{GREEN}{BOLD}>>> MATCH{RESET}  {entry['name']}  ({len(cand)} B at {addr})")
    else:
        print(f"{RED}{BOLD}>>> MISMATCH{RESET}  {entry['name']}  (at {addr})")
        print_status(status, len(cand), size, body)
        print_diff(patched, ref, args.show)

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
