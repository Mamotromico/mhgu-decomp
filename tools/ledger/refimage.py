"""Read the reference executable: its ``.text``, one function's bytes, and their extent.

Shared by the gate and the ledger tools. Everything except :func:`load_text` is pure: it takes
bytes and returns values. The target runs in ARM state (A32); Thumb is not handled.
"""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

# Image base of the loaded NSO (``docs/binary.md``). ``.text`` starts here, so a ledger address
# maps to a plain byte offset from it.
BASE_ADDR = 0x60000000


def load_text(nso) -> bytes | None:
    """The reference ``.text`` for ``nso``, or ``None`` if it cannot be read.

    Served from the gate's cache (``refcache.py``), which extracts it from the NSO on first
    use, so every tool reads the same bytes the gate compares against. It never raises: a
    missing or malformed image yields ``None``.
    """
    import refcache
    try:
        return refcache.load_or_build(Path(nso)).read_bytes()
    except (refcache.RefError, OSError):
        return None


def body_of(text: bytes, addr: str, size: int, base: int = BASE_ADDR) -> bytes | None:
    """Slice a function body out of a decompressed ``.text`` image, or ``None`` if out of range.

    ``addr`` is the ledger's 8-hex address; ``size`` is the body length.
    """
    try:
        off = int(addr, 16) - base
    except ValueError:
        return None
    if off < 0 or size <= 0 or off + size > len(text):
        return None
    return text[off:off + size]


def literal_pool_targets(body: bytes) -> list[tuple[int, int]]:
    """Return ``(instruction offset, target offset)`` for A32 PC-relative word loads.

    Offsets are relative to the function entry. Only the immediate ``ldr rd, [pc, #±imm]``
    form is returned; literal data is not scanned because
    ``body`` must contain exactly the inventory's instruction extent.
    """
    targets: list[tuple[int, int]] = []
    for off in range(0, len(body) - 3, 4):
        word = int.from_bytes(body[off:off + 4], "little")
        if word & 0xF0000000 == 0xF0000000:
            continue
        if word & 0x0FFF0000 not in (0x059F0000, 0x051F0000):
            continue
        imm = word & 0xFFF
        target = off + 8 + (imm if word & 0x00800000 else -imm)
        targets.append((off, target))
    return targets


def function_extent(body: bytes | None, partition: int) -> int:
    """Validate and return the instruction-plus-literal-pool extent for a function.

    ``body`` is exactly the reference instruction span from the inventory and ``partition``
    is the ledger's upper bound. Every referenced pool word must be aligned and lie inside
    that partition. The result covers all instructions, alignment bytes, and pool words;
    it never depends on a candidate's length.
    """
    if body is None:
        raise ValueError("reference instruction bytes are unavailable")
    if not body or len(body) % 4:
        raise ValueError(f"instruction extent must be a positive multiple of 4, got {len(body)}")
    if partition <= 0 or len(body) > partition:
        raise ValueError(f"instruction extent {len(body)} does not fit partition {partition}")
    extent = len(body)
    for insn, target in literal_pool_targets(body):
        if target < 0 or target % 4 or target + 4 > partition:
            raise ValueError(
                f"literal load at +0x{insn:x} targets +0x{target:x}, outside the aligned "
                f"0..0x{partition:x} function partition")
        extent = max(extent, target + 4)
    return extent
