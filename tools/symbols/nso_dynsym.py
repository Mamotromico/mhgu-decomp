#!/usr/bin/env python3
"""Dump the dynamic symbol table of a 32-bit NSO executable.

Finds `.dynamic` through the MOD0 header, then reads DT_SYMTAB/DT_STRTAB and writes
one TSV row per named symbol:

    addr  size  type  bind  defined  name  demangled

`addr` is the image-relative value plus `--base` (default 0x60000000, where the
Switch loader maps the module). `defined` is 0 for imports (st_shndx == 0).

Output is derived from the game: write it under baserom/work/.
"""

import argparse
import pathlib
import struct
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "nso"))
from nso_extract import extract  # noqa: E402

DT_NULL, DT_HASH, DT_STRTAB, DT_SYMTAB, DT_STRSZ, DT_GNU_HASH = 0, 4, 5, 6, 10, 0x6FFFFEF5
STT = {0: "notype", 1: "object", 2: "func", 3: "section", 4: "file", 5: "common", 6: "tls"}
STB = {0: "local", 1: "global", 2: "weak"}


def image(nso: dict) -> bytearray:
    end = max(s["memory_offset"] + s["size"] for s in nso["sections"])
    img = bytearray(end)
    for s in nso["sections"]:
        img[s["memory_offset"]:s["memory_offset"] + s["size"]] = nso["data"][s["name"]]
    return img


def symbol_count(img, dyn) -> int:
    if DT_HASH in dyn:
        return struct.unpack_from("<I", img, dyn[DT_HASH] + 4)[0]  # nchain
    if DT_GNU_HASH in dyn:
        off = dyn[DT_GNU_HASH]
        nbuckets, symoffset, bloom_size, _ = struct.unpack_from("<4I", img, off)
        buckets = off + 16 + 4 * bloom_size
        chains = buckets + 4 * nbuckets
        last = max(struct.unpack_from(f"<{nbuckets}I", img, buckets))
        if last < symoffset:
            return symoffset
        while not struct.unpack_from("<I", img, chains + 4 * (last - symoffset))[0] & 1:
            last += 1
        return last + 1
    return (dyn[DT_STRTAB] - dyn[DT_SYMTAB]) // 16  # usual layout: strtab follows symtab


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("nso", type=pathlib.Path)
    ap.add_argument("-o", "--output", type=pathlib.Path, required=True)
    ap.add_argument("--base", type=lambda s: int(s, 0), default=0x60000000)
    args = ap.parse_args()

    img = image(extract(args.nso))
    mod0 = struct.unpack_from("<I", img, 4)[0]
    if img[mod0:mod0 + 4] != b"MOD0":
        print("MOD0 header not found", file=sys.stderr)
        return 1
    dyn_off = mod0 + struct.unpack_from("<i", img, mod0 + 4)[0]
    dyn = {}
    for i in range(0, 0x1000, 8):
        tag, val = struct.unpack_from("<iI", img, dyn_off + i)
        if tag == DT_NULL:
            break
        dyn.setdefault(tag & 0xFFFFFFFF, val)

    strtab, symtab = dyn[DT_STRTAB], dyn[DT_SYMTAB]
    rows = []
    for i in range(1, symbol_count(img, dyn)):
        name_off, value, size, info, _other, shndx = struct.unpack_from(
            "<IIIBBH", img, symtab + 16 * i)
        if not name_off:
            continue
        end = img.index(b"\0", strtab + name_off)
        name = img[strtab + name_off:end].decode("ascii", "replace")
        defined = shndx != 0
        rows.append([f"{value + args.base:08x}" if defined else "", str(size),
                     STT.get(info & 0xF, str(info & 0xF)), STB.get(info >> 4, str(info >> 4)),
                     "1" if defined else "0", name])

    dem = subprocess.run(["c++filt"], input="\n".join(r[5] for r in rows) + "\n",
                         capture_output=True, text=True, check=True).stdout.splitlines()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w") as f:
        f.write("addr\tsize\ttype\tbind\tdefined\tname\tdemangled\n")
        for r, d in zip(rows, dem):
            f.write("\t".join(r + [d]) + "\n")
    ndef = sum(1 for r in rows if r[4] == "1")
    print(f"{len(rows)} symbols ({ndef} defined, {len(rows) - ndef} imports) -> {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
