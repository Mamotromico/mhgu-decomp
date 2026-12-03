"""The ledger's schema, reader and writer, and the shared progress predicates.

Every tool that reads or writes the ledger takes its definitions from here, so no two
tools can disagree about what an entry means or what counts (``docs/ledger.md``).

Schema (``docs/ledger.md``, Schema)::

    addr  kind  name  name_src  bind  size  origin  unit  decompiled

Entries are keyed by ``addr``; externals have no address and are keyed by ``name``.
An entry's block is not stored: it follows from its address and the block table,
which is ``inventory.blocks.tsv`` from the Ghidra inventory (``read_blocks``).

Progress (``docs/ledger.md``, Progress) counts Capcom's code only::

    counted(e)    := kind != external and origin in (game, mt) and size > 0 and not alias
    decompiled(e) := counted(e) and e.decompiled == true

``is_alias`` is a placeholder returning false until aliases are settled.

Reading checks the header: by default every schema column must be present; a caller
that needs fewer columns names them, so it also reads an older ledger that has them.
``write_entries`` writes a whole ledger in canonical order; ``set_fields`` edits one
entry's columns by rewriting only its line, so every other line stays byte-identical.
"""

from __future__ import annotations

import bisect
import csv
import os
import re
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import NamedTuple

REPO = Path(__file__).resolve().parents[2]
DEFAULT_LEDGER = REPO / "config" / "main" / "ledger.tsv"
DEFAULT_BLOCKS = REPO / "baserom" / "work" / "inventory" / "inventory.blocks.tsv"

# --- schema ---------------------------------------------------------------------------

LEDGER_COLUMNS = ["addr", "kind", "name", "name_src", "bind", "size", "origin", "unit",
                  "decompiled"]

KINDS = ("function", "data", "vtable", "typeinfo", "external")
NAME_SOURCES = ("binary", "donor", "guess", "generated")
BINDS = ("GLOBAL", "WEAK", "LOCAL", "")
# ``origin``: Capcom's code, ``unknown``, or a library id (``nex``, ``pia``, ``curl``).
CAPCOM_ORIGINS = ("game", "mt")
UNKNOWN_ORIGIN = "unknown"
LIBRARY_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
DECOMPILED_VALUES = ("true", "false")

# Kinds with an address; ``external`` is the only one without.
ADDRESSED_KINDS = ("function", "data", "vtable", "typeinfo")

ADDR_RE = re.compile(r"^[0-9a-f]{8}$")
UNIT_SEGMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class LedgerError(Exception):
    pass


def is_origin(value: str) -> bool:
    """``game``, ``mt``, ``unknown``, or a lowercase library id."""
    return bool(LIBRARY_ID_RE.match(value))


def is_library(origin: str) -> bool:
    return is_origin(origin) and origin not in CAPCOM_ORIGINS + (UNKNOWN_ORIGIN,)


def is_address(value: str) -> bool:
    """An 8-digit lowercase hex address, as the ledger writes it."""
    return bool(ADDR_RE.match(value))


def format_addr(addr: int) -> str:
    return f"{addr:08x}"


# --- naming ---------------------------------------------------------------------------

def placeholder_names(kind: str, addr: str) -> tuple[str, ...]:
    """The generated names an entry of ``kind`` at ``addr`` may carry.

    ``func_<addr>`` for a function; ``D_<addr>`` for anything else with an address, or
    ``s_<addr>`` once it is known to be internal (``docs/ledger.md``, Naming).
    Externals always carry their ``.dynsym`` name and have none.
    """
    if kind == "function":
        return (f"func_{addr}",)
    if kind in ADDRESSED_KINDS:
        return (f"D_{addr}", f"s_{addr}")
    return ()


def placeholder_name(kind: str, addr: str) -> str:
    """The default generated name for a new entry."""
    names = placeholder_names(kind, addr)
    if not names:
        raise LedgerError(f"kind {kind!r} has no placeholder name")
    return names[0]


# --- units ----------------------------------------------------------------------------

def is_unit(unit: str) -> bool:
    """Empty, a module ending in ``/`` (``nEnemy/``), or a translation unit
    (``nEnemy/cEm001``). Modules may nest (``nEnemy/boss/cEm100``)."""
    if unit == "":
        return True
    parts = unit.split("/")
    if parts[-1] == "":
        parts = parts[:-1]
    return bool(parts) and all(UNIT_SEGMENT_RE.match(p) for p in parts)


def split_unit(unit: str) -> tuple[str, str]:
    """``(module, file)``: ``("", "")``, ``("nEnemy", "")`` or ``("nEnemy", "cEm001")``."""
    if not unit:
        return "", ""
    if unit.endswith("/"):
        return unit[:-1], ""
    module, _, file = unit.rpartition("/")
    return module, file


def is_translation_unit(unit: str) -> bool:
    """A full ``<module>/<file>`` path, as a decompiled entry needs."""
    module, file = split_unit(unit)
    return bool(module and file) and is_unit(unit)


# --- reading and writing --------------------------------------------------------------

def read_entries(path: Path = DEFAULT_LEDGER,
                 columns: Iterable[str] = LEDGER_COLUMNS) -> list[dict]:
    """The ledger as one dict per record, keyed by the header.

    Raises :class:`LedgerError` when the header lacks any of ``columns``.
    """
    with Path(path).open(newline="") as f:
        reader = csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE)
        header = reader.fieldnames or []
        missing = [c for c in columns if c not in header]
        if missing:
            raise LedgerError(f"{path}: header lacks {', '.join(missing)}")
        return list(reader)


def entry_key(e: dict) -> str:
    """The ledger key: ``addr``, or ``name`` for an external."""
    return e["name"] if e["kind"] == "external" else e["addr"]


def sort_key(e: dict) -> tuple[int, str]:
    """Canonical order: addressed entries by address, then externals by name."""
    return (1, e["name"]) if e["kind"] == "external" else (0, e["addr"])


def _check_field(value: str, where: str) -> str:
    if "\t" in value or "\n" in value or "\r" in value:
        raise LedgerError(f"{where}: field contains a tab or newline: {value!r}")
    return value


def format_entries(entries: Iterable[dict]) -> str:
    """The ledger text: header, then every entry in canonical order."""
    lines = ["\t".join(LEDGER_COLUMNS)]
    for e in sorted(entries, key=sort_key):
        where = f"entry {entry_key(e)}"
        lines.append("\t".join(_check_field(str(e.get(c, "")), where)
                               for c in LEDGER_COLUMNS))
    return "\n".join(lines) + "\n"


def write_entries(path: Path, entries: Iterable[dict]) -> None:
    """Write a whole ledger in canonical order, atomically."""
    path = Path(path)
    text = format_entries(entries)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def set_fields(path: Path, key: str, updates: dict[str, str]) -> list[str]:
    """Set columns of one entry by rewriting only its line; return the columns changed.

    ``key`` is the entry's ``addr``, or its ``name`` for an external. Every other line
    stays byte-identical, so ``git diff`` shows exactly the edited entry.
    """
    path = Path(path)
    if not updates:
        return []
    lines = path.read_text().splitlines(keepends=True)
    if not lines:
        raise LedgerError(f"{path}: empty ledger")
    header = lines[0].rstrip("\n").split("\t")
    for column, value in updates.items():
        if column not in header:
            raise LedgerError(f"{path}: no such column {column!r}")
        _check_field(value, f"{path}: {column}")
    addr_col, kind_col, name_col = (header.index(c) for c in ("addr", "kind", "name"))
    by_name = not is_address(key)
    for i, line in enumerate(lines[1:], start=1):
        fields = line.rstrip("\n").split("\t")
        if by_name:
            if fields[kind_col] != "external" or fields[name_col] != key:
                continue
        elif fields[addr_col] != key:
            continue
        changed = [c for c, v in updates.items() if fields[header.index(c)] != v]
        if not changed:
            return []
        for c in changed:
            fields[header.index(c)] = updates[c]
        lines[i] = "\t".join(fields) + "\n"
        path.write_text("".join(lines))
        return changed
    raise LedgerError(f"{path}: no entry {key}")


# --- blocks ---------------------------------------------------------------------------

class Block(NamedTuple):
    name: str
    start: int
    end: int


def read_blocks(path: Path = DEFAULT_BLOCKS, content_only: bool = True) -> list[Block]:
    """The block table from ``inventory.blocks.tsv``, sorted by start.

    ``content`` blocks are the game image the ledger partitions; ``metadata`` blocks
    (the loader's dynamic-linking structures) are left out unless asked for.
    """
    path = Path(path)
    if not path.exists():
        raise LedgerError(f"{path} not found: run tools/ghidra/inventory.py export")
    blocks = []
    with path.open(newline="") as f:
        reader = csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE)
        for column in ("block", "block_class", "addr", "size"):
            if column not in (reader.fieldnames or []):
                raise LedgerError(f"{path}: header lacks {column}")
        for r in reader:
            if content_only and r["block_class"] != "content":
                continue
            start = int(r["addr"], 16)
            blocks.append(Block(r["block"], start, start + int(r["size"])))
    return sorted(blocks, key=lambda b: b.start)


def block_of(addr: int | str, blocks: list[Block]) -> Block | None:
    """The block holding ``addr``, or ``None``. ``blocks`` must be sorted by start."""
    if isinstance(addr, str):
        addr = int(addr, 16)
    i = bisect.bisect_right([b.start for b in blocks], addr) - 1
    if i >= 0 and addr < blocks[i].end:
        return blocks[i]
    return None


# --- progress -------------------------------------------------------------------------

def is_zero_size(e: dict) -> bool:
    return e["size"] in ("", None) or int(e["size"]) == 0


def is_alias(e: dict) -> bool:
    """Placeholder: alias detection is not settled; no entry is an alias yet."""
    return False


def marked_decompiled(e: dict) -> bool:
    """The entry's ``decompiled`` column: it is in ``src/``, whatever its origin."""
    return e["decompiled"] == "true"


def counted(e: dict) -> bool:
    """In the progress denominator: Capcom's code with bytes, not an alias."""
    return (e["kind"] != "external" and e["origin"] in CAPCOM_ORIGINS
            and not is_zero_size(e) and not is_alias(e))


def decompiled(e: dict) -> bool:
    """In the progress numerator."""
    return counted(e) and marked_decompiled(e)


def progress(entries: Iterable[dict],
             extent: Callable[[dict], int] | None = None) -> dict:
    """Counts and bytes of counted and decompiled entries.

    Keyed ``all`` (Capcom's code), ``game`` and ``mt``; each holds a ``functions`` and an
    ``entries`` (all kinds) bucket. Bytes are the partition ``size`` unless ``extent``
    gives a verified extent per entry (``docs/ledger.md``, Size and extent).
    """
    measure = extent or (lambda e: int(e["size"]))

    def bucket() -> dict:
        return {"total": 0, "decompiled": 0, "total_bytes": 0, "decompiled_bytes": 0}

    out = {origin: {"functions": bucket(), "entries": bucket()}
           for origin in ("all",) + CAPCOM_ORIGINS}
    for e in entries:
        if not counted(e):
            continue
        size = measure(e)
        done = marked_decompiled(e)
        scopes = ["entries"] + (["functions"] if e["kind"] == "function" else [])
        for origin in ("all", e["origin"]):
            for scope in scopes:
                b = out[origin][scope]
                b["total"] += 1
                b["total_bytes"] += size
                if done:
                    b["decompiled"] += 1
                    b["decompiled_bytes"] += size
    return out
