#!/usr/bin/env python3
"""Extract the named symbol tables of a 3DS CRS/CRO module set.

Reads `static.crs` and every `*.cro` in a module directory and writes one TSV row
per named export and named import:

    module  kind  name  demangled  seg  seg_type  offset  addr

- kind: `export` (defined in this module) or `import` (used by it, defined elsewhere).
- seg/offset: for exports, the segment index and offset inside that segment.
- addr: for `static.crs` exports, the absolute address in the static module
  (`code.bin` is loaded at the text segment's base); for CRO exports, the
  module-relative file offset. Empty for imports.

Format reference: 3dbrew "CRO0". Output is derived from the game: write it under
baserom/work/.
"""

import argparse
import pathlib
import struct
import subprocess
import sys

HEADER_FIELDS = [
    "magic", "name", "next", "prev", "file_size", "bss_size", "unk0", "unk1",
    "control", "on_load", "on_exit", "on_unresolved", "code_off", "code_size",
    "data_off", "data_size", "module_name_off", "module_name_size",
    "seg_off", "seg_n", "nexp_off", "nexp_n", "iexp_off", "iexp_n",
    "expstr_off", "expstr_size", "exptree_off", "exptree_n",
    "impmod_off", "impmod_n", "extpatch_off", "extpatch_n",
    "nimp_off", "nimp_n", "iimp_off", "iimp_n", "aimp_off", "aimp_n",
    "impstr_off", "impstr_size",
]
SEG_TYPES = {0: "text", 1: "rodata", 2: "data", 3: "bss"}


def cstr(data: bytes, off: int) -> str:
    end = data.index(b"\0", off)
    return data[off:end].decode("ascii", "replace")


def parse(path: pathlib.Path):
    data = path.read_bytes()
    if data[0x80:0x84] != b"CRO0":
        raise ValueError(f"{path}: not a CRO0 module")
    hdr = dict(zip(HEADER_FIELDS, struct.unpack_from(f"<{len(HEADER_FIELDS)}I", data, 0x80)))
    segs = [struct.unpack_from("<3I", data, hdr["seg_off"] + 12 * i) for i in range(hdr["seg_n"])]
    module = path.stem
    is_static = path.suffix == ".crs"
    rows = []
    for i in range(hdr["nexp_n"]):
        name_off, tag = struct.unpack_from("<2I", data, hdr["nexp_off"] + 8 * i)
        seg, off = tag & 0xF, tag >> 4
        base, _size, stype = segs[seg]
        rows.append({
            "module": module, "kind": "export", "name": cstr(data, name_off),
            "seg": str(seg), "seg_type": SEG_TYPES.get(stype, str(stype)),
            "offset": f"{off:x}", "addr": f"{base + off:08x}",
            "_static": is_static,
        })
    for i in range(hdr["nimp_n"]):
        name_off, _patches = struct.unpack_from("<2I", data, hdr["nimp_off"] + 8 * i)
        rows.append({
            "module": module, "kind": "import", "name": cstr(data, name_off),
            "seg": "", "seg_type": "", "offset": "", "addr": "", "_static": is_static,
        })
    return rows


def demangle(names):
    out = subprocess.run(["c++filt"], input="\n".join(names) + "\n",
                         capture_output=True, text=True, check=True).stdout.splitlines()
    if len(out) != len(names):
        raise RuntimeError("c++filt returned a different number of lines")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("module_dir", type=pathlib.Path,
                    help="directory holding static.crs and *.cro")
    ap.add_argument("-o", "--output", type=pathlib.Path, required=True)
    args = ap.parse_args()

    paths = sorted(args.module_dir.glob("*.crs")) + sorted(args.module_dir.glob("*.cro"))
    if not paths:
        print(f"no modules in {args.module_dir}", file=sys.stderr)
        return 1
    rows = [r for p in paths for r in parse(p)]
    for r, d in zip(rows, demangle([r["name"] for r in rows])):
        r["demangled"] = d

    cols = ["module", "kind", "name", "demangled", "seg", "seg_type", "offset", "addr"]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w") as f:
        f.write("\t".join(cols) + "\n")
        for r in rows:
            f.write("\t".join(r[c] for c in cols) + "\n")

    exports = [r for r in rows if r["kind"] == "export"]
    imports = [r for r in rows if r["kind"] == "import"]
    names = {r["name"] for r in rows}
    print(f"{len(paths)} modules, {len(exports)} exports, {len(imports)} imports, "
          f"{len(names)} unique names -> {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
