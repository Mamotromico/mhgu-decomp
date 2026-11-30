#!/usr/bin/env python3
"""Link a 3DS CRS/CRO module set into one address space, for analysis.

Lays every CRO out above the static module, applies each CRO's internal relocations,
binds every named import (CRO and static) to the exporting module's address, and
writes:

  <out>/code.bin     the static module with its imports from CROs patched in
  <out>/cro.bin      every CRO image, from --base, with .bss space left zeroed
  <out>/layout.tsv   module, segment, type, address, size, file offset
  <out>/labels.tsv   address, name, demangled, module, segment type (exports of all
                     modules)
  <out>/seeds.tsv    function starts: CRO text addresses stored by relocations in
                     CRO data or rodata (vtables, callback tables); bit 0 is Thumb

Unresolved imports are left as they are and counted. Only relocation type 2
(R_ARM_ABS32) is supported; it is the only type MHX uses.

Format reference: 3dbrew "CRO0". Output is derived from the game: write it under
baserom/work/.
"""

import argparse
import collections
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
    "impstr_off", "impstr_size", "unk8_off", "unk8_n", "reloc_off", "reloc_n",
    "unk9_off", "unk9_n",
]
SEG_TYPES = {0: "text", 1: "rodata", 2: "data", 3: "bss"}
ABS32 = 2


def cstr(data, off):
    return data[off:data.index(b"\0", off)].decode("ascii", "replace")


class Module:
    def __init__(self, path):
        self.path = path
        self.name = path.stem
        self.static = path.suffix == ".crs"
        self.raw = path.read_bytes()
        if self.raw[0x80:0x84] != b"CRO0":
            raise ValueError(f"{path}: not a CRO0 module")
        self.h = dict(zip(HEADER_FIELDS, struct.unpack_from(f"<{len(HEADER_FIELDS)}I", self.raw, 0x80)))
        for k in ("iimp_n", "aimp_n", "impmod_n"):
            if self.h[k]:
                raise ValueError(f"{path}: {k} != 0 (indexed/anonymous imports unsupported)")
        self.segs = [list(struct.unpack_from("<3I", self.raw, self.h["seg_off"] + 12 * i))
                     for i in range(self.h["seg_n"])]
        self.base = 0  # load address of the file image (CROs only)
        self.seg_addr = []

    def place(self, base):
        """Assigns addresses; returns the end of the image including .bss."""
        self.base = base
        end = base + len(self.raw)
        bss = (end + 7) & ~7
        self.seg_addr = []
        for off, size, stype in self.segs:
            if stype == 3:
                self.seg_addr.append(bss)
                end = bss + size
            else:
                self.seg_addr.append(base + off)
        return end

    def tag_addr(self, tag):
        return self.seg_addr[tag & 0xF] + (tag >> 4)

    def exports(self):
        for i in range(self.h["nexp_n"]):
            name_off, tag = struct.unpack_from("<2I", self.raw, self.h["nexp_off"] + 8 * i)
            yield cstr(self.raw, name_off), self.tag_addr(tag), SEG_TYPES.get(self.segs[tag & 0xF][2], "?")

    def imports(self):
        for i in range(self.h["nimp_n"]):
            name_off, batch = struct.unpack_from("<2I", self.raw, self.h["nimp_off"] + 8 * i)
            yield cstr(self.raw, name_off), batch

    def batch(self, off):
        """Patch entries of one import batch: (target tag, type, addend)."""
        while True:
            tag, ptype, last, _u0, _u1, addend = struct.unpack_from("<IBBBBI", self.raw, off)
            yield tag, ptype, addend
            if last:
                return
            off += 12

    def relocs(self):
        for i in range(self.h["reloc_n"]):
            tag, ptype, seg, _u0, _u1, addend = struct.unpack_from(
                "<IBBBBI", self.raw, self.h["reloc_off"] + 12 * i)
            yield tag, ptype, seg, addend


class Image:
    def __init__(self, base, size):
        self.base = base
        self.buf = bytearray(size)

    def contains(self, addr):
        return self.base <= addr and addr + 4 <= self.base + len(self.buf)

    def put32(self, addr, value):
        struct.pack_into("<I", self.buf, addr - self.base, value & 0xFFFFFFFF)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("module_dir", type=pathlib.Path, help="directory holding static.crs and *.cro")
    ap.add_argument("code_bin", type=pathlib.Path, help="the static module (ExeFS code.bin)")
    ap.add_argument("--code-base", type=lambda s: int(s, 0), default=0x100000)
    ap.add_argument("--base", type=lambda s: int(s, 0), default=0x2000000,
                    help="load address of the first CRO")
    ap.add_argument("-o", "--out", type=pathlib.Path, required=True)
    args = ap.parse_args()

    static = Module(args.module_dir / "static.crs")
    static.seg_addr = [off for off, _size, _t in static.segs]  # CRS segments are absolute
    cros = [Module(p) for p in sorted(args.module_dir.glob("*.cro"))]
    addr = args.base
    for m in cros:
        addr = (m.place(addr) + 0xFFF) & ~0xFFF
    code = Image(args.code_base, 0)
    code.buf = bytearray(args.code_bin.read_bytes())
    cro = Image(args.base, addr - args.base)
    for m in cros:
        cro.buf[m.base - args.base:m.base - args.base + len(m.raw)] = m.raw

    def image_for(a):
        return code if code.contains(a) else cro if cro.contains(a) else None

    stats = collections.Counter()
    exports = {}
    for m in [static] + cros:
        for name, a, _t in m.exports():
            if name in exports:
                stats["duplicate exports"] += 1
            exports.setdefault(name, a)

    seeds = set()
    for m in cros:
        for tag, ptype, seg, addend in m.relocs():
            if ptype != ABS32:
                raise ValueError(f"{m.name}: relocation type {ptype}")
            cro.put32(m.tag_addr(tag), m.seg_addr[seg] + addend)
            stats["internal relocations"] += 1
            if m.segs[seg][2] == 0 and m.segs[tag & 0xF][2] in (1, 2):
                seeds.add(m.seg_addr[seg] + addend)

    for m in [static] + cros:
        for name, batch in m.imports():
            sym = exports.get(name)
            if sym is None:
                stats["unresolved imports"] += 1
                continue
            for tag, ptype, addend in m.batch(batch):
                if ptype != ABS32:
                    raise ValueError(f"{m.name}: import patch type {ptype}")
                where = m.tag_addr(tag)
                img = image_for(where)
                if img is None:
                    stats["import patches outside the images"] += 1
                    continue
                img.put32(where, sym + addend)
                stats["static import patches" if m.static else "CRO import patches"] += 1

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "code.bin").write_bytes(code.buf)
    (args.out / "cro.bin").write_bytes(cro.buf)
    with (args.out / "layout.tsv").open("w") as f:
        f.write("module\tseg\ttype\taddr\tsize\tfile_off\n")
        for m in cros:
            for i, ((off, size, stype), a) in enumerate(zip(m.segs, m.seg_addr)):
                if size:
                    f.write(f"{m.name}\t{i}\t{SEG_TYPES.get(stype, stype)}\t{a:08x}\t{size:x}\t"
                            f"{'' if stype == 3 else f'{off:x}'}\n")
    rows = [(a, name, m.name, t) for m in [static] + cros for name, a, t in m.exports()]
    dem = subprocess.run(["c++filt"], input="".join(r[1] + "\n" for r in rows),
                         capture_output=True, text=True, check=True).stdout.splitlines()
    with (args.out / "labels.tsv").open("w") as f:
        f.write("addr\tname\tdemangled\tmodule\tseg_type\n")
        for (a, name, mod, t), dn in zip(rows, dem):
            f.write(f"{a:08x}\t{name}\t{dn}\t{mod}\t{t}\n")
    with (args.out / "seeds.tsv").open("w") as f:
        f.write("addr\n")
        for a in sorted(seeds):
            f.write(f"{a:08x}\n")
    stats["seeds"] = len(seeds)
    print(f"{len(cros)} CROs at {args.base:#x}-{addr:#x}; {dict(stats)} -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
