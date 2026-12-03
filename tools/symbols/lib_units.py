#!/usr/bin/env python3
"""Library ids and units from another decompilation's file list.

OdysseyDecomp's ``data/file_list.yml`` groups every function of Super Mario Odyssey by
the object file that holds it, following the build tree: NEX under
``NintendoSDK-NEX/``, curl under ``NintendoSDK-NEX/Externals/curl/``, the SDK's own
objects under ``NintendoSDK/``. The SDK libraries the two games share are the same
source, so a mangled name both binaries hold names the same object. This module reads
the list into ``mangled name -> object path`` and maps an object path to a library id
and a ledger unit (``docs/ledger.md``, Units):

    NintendoSDK-NEX/Externals/curl/lib/url.o  ->  curl, nex/Externals/curl/lib/url

Objects outside the libraries (the game, sead, ``UNKNOWN``) map to nothing. Odyssey is
AArch64: names whose mangling depends on the data model (``size_t`` is ``m`` there,
``j`` here) do not match, which only costs coverage.

    python3 tools/symbols/lib_units.py baserom/work/ref/OdysseyDecomp/data/file_list.yml

prints the objects per library. Stdlib only: the file list is parsed line by line.
"""

from __future__ import annotations

import argparse
import collections
import re
import sys
from pathlib import Path

# Object path prefix -> (library id, unit prefix). Longest prefix first.
LIBRARY_ROOTS = (
    ("NintendoSDK-NEX/Externals/curl/", "curl", "nex/Externals/curl/"),
    ("NintendoSDK-NEX/Externals/zlib/", "zlib", "nex/Externals/zlib/"),
    ("NintendoSDK-NEX/Extern/wslay/", "wslay", "nex/Extern/wslay/"),
    ("NintendoSDK-NEX/", "nex", "nex/"),
    ("NintendoSDK/", "nnsdk", "nnsdk/"),
)

_OBJECT_RE = re.compile(r"^(\S.*):\s*$")
_LABEL_RE = re.compile(r"^\s+(?:- )?label:\s*(\S.*)?$")
_LIST_ITEM_RE = re.compile(r"^\s+- (\S+)\s*$")
_SEGMENT_BAD = re.compile(r"[^A-Za-z0-9_]")


def read_file_list(path: Path) -> dict[str, str]:
    """``mangled name -> object path`` for every labelled function.

    A label is a single name (``label: _Z...``) or a list of aliases on the lines that
    follow (``label:`` then ``- _Z...``). Names held by more than one object are left
    out: they say nothing about where a function lives.
    """
    owner: dict[str, str] = {}
    shared: set[str] = set()
    obj = None
    in_label_list = False
    with Path(path).open() as f:
        for line in f:
            line = line.rstrip("\n")
            m = _OBJECT_RE.match(line)
            if m and not line.startswith(" "):
                obj = m.group(1).strip("'\"")
                in_label_list = False
                continue
            m = _LABEL_RE.match(line)
            if m:
                value = (m.group(1) or "").strip()
                in_label_list = value == ""
                if value:
                    _own(owner, shared, value.strip("'\""), obj)
                continue
            if in_label_list:
                m = _LIST_ITEM_RE.match(line)
                if m:
                    _own(owner, shared, m.group(1).strip("'\""), obj)
                    continue
                in_label_list = False
    for name in shared:
        owner.pop(name, None)
    return owner


def _own(owner: dict[str, str], shared: set[str], name: str, obj: str | None) -> None:
    if obj is None:
        return
    if name in owner and owner[name] != obj:
        shared.add(name)
    owner[name] = obj


def library_of(obj: str) -> tuple[str, str] | None:
    """``(library id, unit)`` for an object path, or ``None`` outside the libraries."""
    for prefix, library, unit_prefix in LIBRARY_ROOTS:
        if obj.startswith(prefix):
            rest = obj[len(prefix):]
            if rest.endswith(".o"):
                rest = rest[:-2]
            parts = [_SEGMENT_BAD.sub("_", p) for p in rest.split("/") if p]
            parts = [p if not p[0].isdigit() else "_" + p for p in parts]
            return library, unit_prefix + "/".join(parts)
    return None


def library_names(path: Path) -> dict[str, tuple[str, str]]:
    """``mangled name -> (library id, unit)`` for the library functions of a file list."""
    out = {}
    for name, obj in read_file_list(path).items():
        lib = library_of(obj)
        if lib:
            out[name] = lib
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("file_list", type=Path, help="OdysseyDecomp data/file_list.yml")
    args = ap.parse_args(argv)
    names = library_names(args.file_list)
    objects = collections.Counter()
    functions = collections.Counter()
    for library, unit in set(names.values()):
        objects[library] += 1
    for library, _ in names.values():
        functions[library] += 1
    for library in sorted(functions):
        print(f"{library}\t{objects[library]} objects\t{functions[library]} names")
    return 0


if __name__ == "__main__":
    sys.exit(main())
