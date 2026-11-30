#!/usr/bin/env python3
"""Extract a decrypted 3DS cartridge image (.3ds / .cci) into ExeFS/ and RomFS/.

The layout matches the 3DS donor already in baserom/: ExeFS/code.bin is the
decompressed main program, RomFS/ holds the game's file tree (static.crs and the
.cro modules under modules_*/).

    python3 tools/symbols/ctr_extract.py baserom/mhxx.3ds -o baserom/work/3ds-mhxx

Only the first NCCH partition (the game) is extracted. The image must be decrypted
(GodMode9 "Decrypt file"); encrypted partitions are refused.
"""

from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

MEDIA = 0x200
NO_CRYPTO = 0x04


def blz_decompress(data: bytes) -> bytes:
    """Bottom-up LZSS used for the ExeFS .code section."""
    top_bottom, delta = struct.unpack_from("<II", data, len(data) - 8)
    out = bytearray(data) + bytes(delta)
    dst = len(out)
    src = len(data) - (top_bottom >> 24)
    stop = len(data) - (top_bottom & 0xFFFFFF)
    while src > stop:
        src -= 1
        control = data[src]
        for _ in range(8):
            if src <= stop:
                break
            if control & 0x80:
                src -= 2
                seg = data[src] | data[src + 1] << 8
                size = (seg >> 12) + 3
                disp = (seg & 0xFFF) + 2
                for _ in range(size):
                    out[dst - 1] = out[dst + disp]
                    dst -= 1
            else:
                src -= 1
                dst -= 1
                out[dst] = data[src]
            control = (control << 1) & 0xFF
    return bytes(out)


def ncch_partition(f) -> int:
    f.seek(0)
    h = f.read(0x200)
    if h[0x100:0x104] != b"NCSD":
        raise SystemExit("not an NCSD (.3ds) image")
    off, size = struct.unpack_from("<II", h, 0x120)
    return off * MEDIA


def extract_exefs(f, base: int, compressed: bool, out: Path) -> list[str]:
    f.seek(base)
    hdr = f.read(0x200)
    out.mkdir(parents=True, exist_ok=True)
    names = []
    for i in range(10):
        name, off, size = struct.unpack_from("<8sII", hdr, 16 * i)
        name = name.rstrip(b"\0").decode()
        if not name:
            continue
        f.seek(base + 0x200 + off)
        data = f.read(size)
        if name == ".code":
            name = "code.bin"
            if compressed:
                data = blz_decompress(data)
        (out / name).write_bytes(data)
        names.append(f"{name} {len(data):#x}")
    return names


def extract_romfs(f, base: int, out: Path) -> int:
    f.seek(base)
    ivfc = f.read(0x60)
    if ivfc[:4] != b"IVFC":
        raise SystemExit("RomFS: no IVFC header")
    master = struct.unpack_from("<I", ivfc, 0x08)[0]
    bs = 1 << struct.unpack_from("<I", ivfc, 0x4C)[0]
    l3 = base + (0x60 + master + bs - 1) // bs * bs
    f.seek(l3)
    h = struct.unpack("<10I", f.read(0x28))
    dir_meta_off, file_meta_off, data_off = h[3], h[7], h[9]
    f.seek(l3 + dir_meta_off)
    dirs = f.read(h[4])
    f.seek(l3 + file_meta_off)
    files = f.read(h[8])
    count = 0

    def name(buf, o, n):
        return buf[o:o + n].decode("utf-16-le")

    def walk(d: int, path: Path):
        nonlocal count
        path.mkdir(parents=True, exist_ok=True)
        _, _, child, file = struct.unpack_from("<4I", dirs, d)
        while file != 0xFFFFFFFF:
            _, sibling, doff, dsize, _, nlen = struct.unpack_from("<IIQQII", files, file)
            p = path / name(files, file + 0x20, nlen)
            f.seek(l3 + data_off + doff)
            with p.open("wb") as o:
                left = dsize
                while left:
                    chunk = f.read(min(left, 1 << 20))
                    o.write(chunk)
                    left -= len(chunk)
            count += 1
            file = sibling
        while child != 0xFFFFFFFF:
            _, sibling, _, _, _, nlen = struct.unpack_from("<6I", dirs, child)
            walk(child, path / name(dirs, child + 0x18, nlen))
            child = sibling

    walk(0, out)
    return count


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--no-romfs", action="store_true")
    a = ap.parse_args()
    out = Path(a.out)
    with open(a.image, "rb") as f:
        ncch = ncch_partition(f)
        f.seek(ncch)
        n = f.read(0x200)
        if n[0x100:0x104] != b"NCCH":
            raise SystemExit("partition 0 is not an NCCH")
        if not n[0x18F] & NO_CRYPTO:
            raise SystemExit("partition 0 is encrypted; decrypt the image first (GodMode9)")
        product = n[0x150:0x160].rstrip(b"\0").decode()
        print(f"{product} title {struct.unpack_from('<Q', n, 0x118)[0]:016x}")
        exh_size = struct.unpack_from("<I", n, 0x180)[0]
        f.seek(ncch + 0x200)
        exh = f.read(0x800)
        out.mkdir(parents=True, exist_ok=True)
        (out / "exheader.bin").write_bytes(exh[:max(exh_size, 0x400)])
        compressed = bool(exh[0x0D] & 1)
        exefs_off, _ = struct.unpack_from("<II", n, 0x1A0)
        for line in extract_exefs(f, ncch + exefs_off * MEDIA, compressed, out / "ExeFS"):
            print("ExeFS", line)
        romfs_off, romfs_size = struct.unpack_from("<II", n, 0x1B0)
        if romfs_size and not a.no_romfs:
            print("RomFS files", extract_romfs(f, ncch + romfs_off * MEDIA, out / "RomFS"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
