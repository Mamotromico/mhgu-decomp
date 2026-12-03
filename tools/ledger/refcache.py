"""The cached reference ``.text`` for the byte gate — direct NSO extraction, no Ghidra.

The byte gate (``tools/ledger/bytegate.py``) compares a compiled function against the
original bytes. Every function lives in ``.text``, and the NSO's decompressed ``.text``
is exactly the loaded block's bytes: the image's relocations all land in ``.data`` and
``.got``, and ``.text`` carries none (checked once against a Ghidra memory dump; the
loader only pads the block end, see ``docs/binary.md``). So the reference is a slice
of the NSO, extracted with pure-Python LZ4 (``tools/nso/nso_extract.py``).

``.text`` is extracted once, written as ``.text_60000000.bin`` (``<block>_<startHex>``,
from which the gate reads the block start) and served to every later gate run.

Cache key
---------
The bytes are a pure function of the NSO file, so the key is the NSO identity plus the
extractor version — the same fingerprint convention ``gotmap`` uses:
``{path, size, mtime_ns}`` plus ``CACHE_VERSION`` (bump when the extraction logic
changes). A sha256 of the block is recorded in the sidecar and verified on every serve,
so a corrupted or truncated bin rebuilds instead of silently mis-gating; writes are
atomic (temp file + rename), so an interrupted run never leaves a half-written block.

Usage::

    python3 tools/ledger/refcache.py                 # ensure the cache, print its digest
    python3 tools/ledger/refcache.py --refresh       # drop and rebuild it from the NSO
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools" / "nso"))

import nso_extract  # noqa: E402

DEFAULT_NSO = REPO / "baserom" / "main.nso"
DEFAULT_CACHE_DIR = REPO / "baserom" / "work" / "bytegate" / "refcache"

# The image base / loaded start of .text (docs/architecture.md -> memory map). Kept in
# sync with refimage.BASE_ADDR; the NSO header's memory_offset for .text is 0.
TEXT_BLOCK = ".text"
TEXT_START = 0x60000000

BIN_NAME = f"{TEXT_BLOCK}_{TEXT_START:08x}.bin"
SIDECAR_NAME = "refcache.json"

# Bump when the extraction logic or block set changes (the extractor version half of
# the cache key; the other half is the NSO fingerprint).
CACHE_VERSION = 1


class RefError(Exception):
    """The reference cache cannot be built or served (missing/corrupt NSO)."""


def fingerprint(nso: Path) -> dict:
    """The NSO identity, in gotmap's convention: path, size, mtime."""
    try:
        stat = Path(nso).stat()
    except OSError as e:
        raise RefError(f"cannot stat NSO {nso}: {e}") from e
    return {"path": str(nso), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def extract_text(nso: Path) -> bytes:
    """The decompressed ``.text`` of ``nso`` — the same bytes revalidate gates against.

    Raises :class:`RefError` with an actionable cause when the image cannot be read;
    a truncated or non-NSO file is never served as a reference.
    """
    try:
        return nso_extract.extract(Path(nso))["data"]["text"]
    except (nso_extract.NsoError, OSError, KeyError) as e:
        raise RefError(f"cannot extract .text from {nso}: {e}") from e


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sidecar(cache_dir: Path) -> dict | None:
    """The parsed sidecar, or ``None`` when absent/corrupt (both mean "no cache")."""
    path = cache_dir / SIDECAR_NAME
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return None
    return payload if isinstance(payload, dict) else None


def _atomic_write(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` via a temp file + rename (interrupt-safe)."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _write(cache_dir: Path, nso: Path, text: bytes) -> None:
    """(Re)build the bin and sidecar together so they can never disagree."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write(cache_dir / BIN_NAME, text)
    payload = {
        "version": CACHE_VERSION,
        "nso": fingerprint(nso),
        "block": TEXT_BLOCK,
        "start": f"{TEXT_START:08x}",
        "size": len(text),
        "sha256": _sha256(text),
    }
    _atomic_write(cache_dir / SIDECAR_NAME,
                  (json.dumps(payload, indent=1, sort_keys=True) + "\n").encode())


def _serves(payload: dict, nso: Path, bin_path: Path) -> bool:
    """Whether the cached bin is current, intact, and byte-identical to what was written.

    Fingerprint mismatch means a different/changed NSO; a digest mismatch means the bin
    was corrupted or truncated after writing (bit rot, a killed non-atomic writer). Both
    rebuild rather than mis-gate: the gate's authority is the original bytes, so the
    cache is only ever a faithful copy or absent.
    """
    if payload.get("version") != CACHE_VERSION:
        return False
    if payload.get("nso") != fingerprint(nso):
        return False
    try:
        blob = bin_path.read_bytes()
    except OSError:
        return False
    return len(blob) == payload.get("size") and _sha256(blob) == payload.get("sha256")


def load_or_build(nso: Path = DEFAULT_NSO, cache_dir: Path = DEFAULT_CACHE_DIR,
                  *, refresh: bool = False) -> Path:
    """The cached ``.text`` block .bin, extracting it from the NSO when absent or stale.

    ``refresh`` forces a rebuild even when the cache is current (the NSO may have been
    replaced with a same-size/same-mtime stand-in; the caller asking explicitly is the
    escape hatch).
    """
    nso, cache_dir = Path(nso), Path(cache_dir)
    bin_path = cache_dir / BIN_NAME
    if not refresh:
        payload = _sidecar(cache_dir)
        if payload is not None and _serves(payload, nso, bin_path):
            return bin_path
    text = extract_text(nso)
    _write(cache_dir, nso, text)
    return bin_path


def _fmt_size(n: int) -> str:
    return f"{n} B ({n / 1024 / 1024:.1f} MiB)"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--nso", type=Path, default=DEFAULT_NSO)
    ap.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR,
                    help="where the cached block lives (default under baserom/work)")
    ap.add_argument("--refresh", action="store_true",
                    help="drop and rebuild the cache from the NSO, even when current")
    args = ap.parse_args(argv)

    try:
        path = load_or_build(args.nso, args.cache_dir, refresh=args.refresh)
    except RefError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    blob = path.read_bytes()
    print(f"cache:  {path}")
    print(f"  nso:  {args.nso}  ({fingerprint(args.nso)['size']} B, "
          f"mtime_ns={fingerprint(args.nso)['mtime_ns']})")
    print(f"  block {TEXT_BLOCK} @{TEXT_START:#010x}  {_fmt_size(len(blob))}  "
          f"sha256={_sha256(blob)}")

    return 0

if __name__ == "__main__":
    raise SystemExit(main())
