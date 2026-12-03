#!/usr/bin/env python3
"""Decide each function's origin: ``game``, ``mt``, a library id, or ``unknown``.

``origin`` is the ledger column that says whose code an entry is (``docs/ledger.md``,
Schema; ``docs/architecture.md``, Origin). This tool decides it for every function
start and for the named data objects and vtables, from names, link order and calls,
and records the evidence; ``gen_ledger.py`` reads the result:

    python3 tools/symbols/classify.py -o baserom/work/symbols/origin_mhgu.tsv

Each step only fills what the earlier steps left open:

1. ``name``: library namespaces and names (``nn::nex`` -> nex, ``nn::pia`` and
   ``pead`` -> pia, other ``nn::`` -> nnsdk, ``__aeabi_*``/``__cxa_*``/``_init`` -> rt,
   zlib's allocator hooks -> zlib). Every other namespace-qualified name, plus
   ``nnMain`` and ``nninitStartup``, is Capcom's.
2. ``odyssey``: OdysseyDecomp's file list (``lib_units.py``) sets the library and the
   unit of the names it holds.
3. ``string``: a function without a usable name that references a library's marker
   strings (``LIBRARY_STRINGS``: curl's and zlib's messages, the middleware version
   strings) is that library's.
4. ``region``: Capcom's code splits into ``mt`` and ``game`` by link order. Names seed
   the two layers (``MT_SEEDS``, ``GAME_SEEDS``); a run of fewer than ``MIN_RUN`` seeds
   takes the layer around it (header code emitted in the other layer's objects, or a
   game class named like an engine one). Capcom functions between two seeds of the
   same layer take it; between seeds of different layers they stay unknown.
5. ``inline``: a run of at most ``INLINE_RUN`` library-named functions between named
   functions of one other origin is header code emitted in that origin's objects (NEX
   and Pia classes in MtNet, ``nn::os`` in Pia); it takes that origin, the convention
   of Odyssey's file list: code goes with the object that emits it.
6. ``neighbours``: a function without a usable name between two classified functions
   of the same origin takes it, and their unit when they share one.
7. ``calls``: in a run of open functions between two origins, a function whose
   classified callers (or, without any, callees) all have the origin on one side takes
   it, sweeping in from that side: functions without call evidence are skipped, the
   first that points elsewhere stops the sweep, so the two sides never cross. Steps 6
   and 7 repeat until neither changes anything.
8. Everything else is ``unknown``.

Data: a class's vtables take the origin of its constructor; another named object
takes the origin most functions of its innermost scope have (``vtable for X`` and
``X::member`` belong to X; a library name only looks at its own class), else its
name's library.

Output columns ``addr origin unit evidence``; ``--boundaries`` lists every change of
origin between classified functions in address order, with the names on each side
and the unknown functions between, for review. ``--holdout`` hides that fraction of the step 1-5 labels, reruns steps 6-7
and reports how often they agree. Output is derived from the game: write it under
baserom/work/.
"""

from __future__ import annotations

import argparse
import collections
import csv
import random
import re
import sys
from typing import NamedTuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lib_units  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
WORK = REPO / "baserom" / "work"

COLUMNS = ["addr", "origin", "unit", "evidence"]
BOUNDARY_COLUMNS = ["before", "before_name", "before_origin", "after", "after_name",
                    "after_origin", "open_between"]
EVIDENCE = ("name", "odyssey", "string", "region", "inline", "neighbours", "calls", "vtable",
            "scope", "none")
UNKNOWN = "unknown"
CAPCOM = ("game", "mt")
# A run of fewer seeds than this takes the layer around it. Header code of one layer
# emitted in the other's objects, and game classes named like engine ones, form runs of
# up to about 60; the layer changes in the link order are runs of over 200.
MIN_RUN = 100
# A run of at most this many library-named functions between named functions of one
# other origin is header code emitted in that origin's objects.
INLINE_RUN = 64

# Library names, first match wins. Applied to Ghidra's qualified (demangled) names.
LIBRARY_NAMES = (
    (re.compile(r"^nn::nex::"), "nex"),
    (re.compile(r"^(nn::pia::|pead::)"), "pia"),
    (re.compile(r"^nn::"), "nnsdk"),
    (re.compile(r"^__nnDetail"), "nnsdk"),
    (re.compile(r"^(malloc|free|calloc|realloc|aligned_alloc)$"), "nnsdk"),
    (re.compile(r"^(__aeabi_|__cxa_)"), "rt"),
    (re.compile(r"^_(init|fini)$"), "rt"),
    (re.compile(r"^z(calloc|cfree)$"), "zlib"),
)
# Strings only a library's own code references: curl's option and error texts, zlib's
# error messages, and the version strings every Nintendo middleware library embeds.
LIBRARY_STRINGS = (
    (re.compile(r"CURLOPT_|Curl_|libcurl|DNS cache|splay node|multi handle"), "curl"),
    (re.compile(r"incorrect header check|invalid distance too far back"
                r"|incorrect (data|length) check|unknown compression method"
                # zlib's error table (zutil.c), matched whole
                r"|^(stream error|data error|insufficient memory|buffer error"
                r"|incompatible version)$"), "zlib"),
    (re.compile(r"^SDK MW\+Nintendo\+NEX"), "nex"),
    (re.compile(r"^SDK (MW|Private)\+Nintendo\+(Pia|nn::pia)"), "pia"),
)
# Flat names that are Capcom's: the program entry points the SDK calls.
CAPCOM_FLAT = frozenset({"nnMain", "nninitStartup"})
# Names that say nothing about the function: Ghidra's placeholders and thunks, and
# deleting destructors carried without their class.
UNNAMED_RE = re.compile(r"^(FUN_|thunk_|operator[. ]|<EXTERNAL>)")

# Roots (the first component of a qualified name) that seed a layer. MT Framework:
# the Mt* core, the Switch platform layer and the engine's units, systems, resources
# and helpers. Game: Monster Hunter's own namespaces and units.
MT_SEEDS = re.compile(
    r"^(Mt\w*|nNX|nDraw|nCollision|nNetwork|nGraphComponent|nAI|nApplet"
    r"|c(Resource|Unit|GUI\w*|AISv\w*|Grid\w*|Sound\w*|Wind|Tree|NodeParam)"
    r"|u(Model|BaseModel|Effect\w*|Cns\w*|Chain|Coord|\w+Filter|Grass2?|GUI\w*|ISC|Light"
    r"|Material\w*|Mirage|Mirror|Movie|Scheduler|ScreenSpace|Shadow|SimSoftBody|Sky"
    r"|Water|Wind|ProjectionEffect|ScrollCollision\w*|Geometry\w*|DynamicSbc|SimpleEffect"
    r"|Facial|FullbodyIK\w*|EnvMap|DPEnvMap|BaseEffect)"
    r"|s(Render|Sound|Collision|Resource|GUI|Effect|GpuParticle|Main|Pad|Scene|Shadow"
    r"|Unit|Vibration|AI|App|Camera|Capture|DLC)"
    r"|nLayout|rDLCPackage|cStateMachineBase"
    r"|r(Archive|Navigation\w*|AI\w*|EffectList|Sound\w*|GUI\w*|Grass\w*|Shader\w*"
    r"|Effect2D|EffectAnim|Vertices|Nulls|CollisionObj|DynamicSbc|Geometry\w*))$")
GAME_SEEDS = re.compile(
    r"^(nEnemy|nEquip|nFesta\w*|nMonNyan\w*|nPast\w*|nUIUtility|nAreaConnect"
    r"|uPlayer\w*|uShell\w*|uOtomo\w*|uUI\w*|uQuest\w*|uFesta?\w*|uMh\w*|uLobby\w*"
    r"|uStageSet|uMotionEffectCamera|cFesta\w*|cEm\w*|cUIO\w*|rMonster\w*|rShell"
    r"|sPlayer|sVillage|sGameControl|sEventCtrl|sSoundControl|sUI)$")


# --- inputs ---------------------------------------------------------------------------

def read_tsv(path: Path) -> list[dict]:
    with Path(path).open(newline="") as f:
        return list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))


def read_starts(path: Path) -> list[int]:
    return sorted(int(r["addr"], 16) for r in read_tsv(path))


def read_functions(path: Path) -> dict[int, tuple[str, int]]:
    """``addr -> (qualified name, size)`` from the Ghidra inventory."""
    return {int(r["addr"], 16): (r["name"], int(r["size"] or 0))
            for r in read_tsv(path) if r["kind"] == "function" and r["addr"]}


class Calls(NamedTuple):
    """``function -> callers`` and ``function -> callees`` (``call`` and ``tail``)."""
    callers: dict[int, set[int]]
    callees: dict[int, set[int]]


def read_refs(path: Path) -> tuple[Calls, dict[int, list[str]]]:
    """From the call graph: the calls both ways, and ``function -> strings``."""
    calls = Calls(collections.defaultdict(set), collections.defaultdict(set))
    strings = collections.defaultdict(list)
    for r in read_tsv(path):
        if r["kind"] in ("call", "tail") and r["target"]:
            caller, callee = int(r["entry"], 16), int(r["target"], 16)
            if caller != callee:
                calls.callers[callee].add(caller)
                calls.callees[caller].add(callee)
        elif r["kind"] == "str" and r["text"]:
            strings[int(r["entry"], 16)].append(r["text"])
    return calls, strings


# --- names ----------------------------------------------------------------------------

def library_of_name(name: str) -> str | None:
    for pattern, library in LIBRARY_NAMES:
        if pattern.search(name):
            return library
    return None


def is_library(origin: str) -> bool:
    return origin not in CAPCOM + (UNKNOWN,)


def is_capcom_name(name: str) -> bool:
    """A name that places the function in Capcom's code (step 1)."""
    if not name or UNNAMED_RE.match(name) or library_of_name(name):
        return False
    return "::" in name or name in CAPCOM_FLAT


def has_usable_name(name: str) -> bool:
    """A name that steps 1 and 2 act on: a library name or a Capcom one."""
    return bool(library_of_name(name)) or is_capcom_name(name)


def root_of(name: str) -> str | None:
    """The first component of a qualified name; ``None`` for templates, whose code
    goes wherever they are instantiated."""
    root = name.split("::", 1)[0]
    if "<" in root or not root:
        return None
    return root


def seed_layer(name: str) -> str | None:
    root = root_of(name)
    if root is None:
        return None
    if MT_SEEDS.match(root):
        return "mt"
    if GAME_SEEDS.match(root):
        return "game"
    return None


# --- classification -------------------------------------------------------------------

class Label(dict):
    """``addr -> (origin, unit, evidence)`` with helpers."""

    def origin(self, addr: int) -> str | None:
        got = self.get(addr)
        return got[0] if got else None


def library_of_strings(texts: list[str]) -> str | None:
    """The one library whose marker strings ``texts`` hold, if exactly one."""
    found = {library for text in texts for pattern, library in LIBRARY_STRINGS
             if pattern.search(text)}
    return found.pop() if len(found) == 1 else None


def label_strings(starts, names, labels: Label, strings: dict[int, list[str]]) -> int:
    """Step 3. Functions without a usable name that reference a library's markers."""
    changed = 0
    for addr in starts:
        if addr in labels or has_usable_name(names.get(addr, ("", ""))[0]):
            continue
        library = library_of_strings(strings.get(addr, []))
        if library:
            labels[addr] = (library, "", "string")
            changed += 1
    return changed


def label_names(starts, names, odyssey) -> tuple[Label, set[int]]:
    """Steps 1 and 2. Returns the labels and the Capcom-named functions."""
    labels = Label()
    capcom = set()
    for addr in starts:
        name, mangled = names.get(addr, ("", ""))
        if mangled in odyssey:
            library, unit = odyssey[mangled]
            labels[addr] = (library, unit, "odyssey")
            continue
        library = library_of_name(name)
        if library:
            labels[addr] = (library, "", "name")
        elif is_capcom_name(name):
            capcom.add(addr)
    return labels, capcom


def smooth_runs(seeds: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """Runs of fewer than ``MIN_RUN`` seeds take the layer around them.

    The shortest such run merges into its neighbours first (into both when they agree,
    else into the longer one), until every run is long enough or one run is left.
    """
    runs = []
    for addr, layer in seeds:
        if runs and runs[-1][0] == layer:
            runs[-1][1].append(addr)
        else:
            runs.append([layer, [addr]])
    while len(runs) > 1:
        i = min(range(len(runs)), key=lambda k: (len(runs[k][1]), k))
        if len(runs[i][1]) >= MIN_RUN:
            break
        before = runs[i - 1] if i > 0 else None
        after = runs[i + 1] if i + 1 < len(runs) else None
        if before and after and before[0] == after[0]:
            before[1].extend(runs[i][1] + after[1])
            del runs[i:i + 2]
        elif before and (not after or len(before[1]) >= len(after[1])):
            before[1].extend(runs[i][1])
            del runs[i]
        else:
            after[1][:0] = runs[i][1]
            del runs[i]
    return [(a, layer) for layer, addrs in runs for a in addrs]


def label_regions(capcom: set[int], names, labels: Label) -> list[tuple[int, int]]:
    """Step 4. Returns the boundaries as ``(last seed, next seed)`` pairs."""
    order = sorted(capcom)
    seeds = smooth_runs([(a, layer) for a in order
                             if (layer := seed_layer(names[a][0]))])
    layer_at = dict(seeds)
    boundaries = []
    seed_index = [i for i, a in enumerate(order) if a in layer_at]
    for i, j in zip(seed_index, seed_index[1:]):
        a, b = order[i], order[j]
        labels[a] = (layer_at[a], "", "region")
        if layer_at[a] == layer_at[b]:
            for addr in order[i + 1:j]:
                labels[addr] = (layer_at[a], "", "region")
        else:
            boundaries.append((a, b))
    if seed_index:
        last = order[seed_index[-1]]
        labels[last] = (layer_at[last], "", "region")
    return boundaries


def label_inline(starts, labels: Label, capcom: set[int]) -> int:
    """Step 5. Short library-named runs between named functions of one other origin."""
    named = [a for a in starts if a in capcom or
             (labels.get(a) and labels[a][2] in ("name", "odyssey"))]
    groups = []  # [origin, [addr, ...]] for consecutive named functions of one origin
    for addr in named:
        origin = labels.origin(addr) or UNKNOWN
        if groups and groups[-1][0] == origin:
            groups[-1][1].append(addr)
        else:
            groups.append([origin, [addr]])
    changed = 0
    k = 0
    while k < len(groups):
        host = groups[k][0]
        j, count = k + 1, 0
        while (j < len(groups) and groups[j][0] != host and is_library(groups[j][0])
               and count <= INLINE_RUN):
            count += len(groups[j][1])
            j += 1
        if (host != UNKNOWN and j > k + 1 and j < len(groups) and groups[j][0] == host
                and count <= INLINE_RUN):
            for origin, addrs in groups[k + 1:j]:
                for addr in addrs:
                    labels[addr] = (host, "", "inline")
                    changed += 1
            k = j
        else:
            k += 1
    return changed


def label_neighbours(starts, labels: Label) -> int:
    """Step 6. Open functions between two classified functions of the same origin."""
    known = [a for a in starts if a in labels]
    filled = {}
    k = 0
    for addr in starts:
        if addr in labels:
            continue
        while k < len(known) and known[k] < addr:
            k += 1
        if k == 0 or k == len(known):
            continue
        before, after = labels[known[k - 1]], labels[known[k]]
        if before[0] == after[0] and before[0] != UNKNOWN:
            unit = before[1] if before[1] == after[1] else ""
            filled[addr] = (before[0], unit, "neighbours")
    labels.update(filled)
    return len(filled)


def call_verdict(addr: int, labels: Label, calls: Calls) -> str | None:
    """The one origin of ``addr``'s classified callers, or of its callees when no caller
    is classified; ``None`` without either; ``UNKNOWN`` when they disagree. Callers
    come first: code calls into lower layers (game into the engine, everything into
    the libraries), so a callee's origin is weaker evidence."""
    for table in (calls.callers, calls.callees):
        origins = {labels.origin(c) for c in table.get(addr, ()) if c in labels}
        origins.discard(UNKNOWN)
        if origins:
            return origins.pop() if len(origins) == 1 else UNKNOWN
    return None


def label_calls(starts, labels: Label, calls: Calls) -> int:
    """Step 7, one round. In each run of open functions, sweep in from each side: label
    those whose calls agree with that side's origin, skip those without call evidence,
    stop at the first that points elsewhere. Everything a sweep labels lies before
    anything that contradicts it, so the two sides never cross."""
    filled = {}
    i = 0
    while i < len(starts):
        if starts[i] in labels:
            i += 1
            continue
        j = i
        while j < len(starts) and starts[j] not in labels:
            j += 1
        run = starts[i:j]
        verdicts = [call_verdict(a, labels, calls) for a in run]
        for side, order in (((i - 1), range(len(run))),
                            ((j), range(len(run) - 1, -1, -1))):
            origin = labels.origin(starts[side]) if 0 <= side < len(starts) else None
            if origin in (None, UNKNOWN):
                continue
            for k in order:
                if verdicts[k] is None:
                    continue
                if verdicts[k] != origin:
                    break
                filled[run[k]] = (origin, "", "calls")
        i = j
    labels.update(filled)
    return len(filled)


def fill(starts, labels: Label, calls: Calls) -> None:
    """Steps 6 and 7 in turn until neither labels anything: a function placed by its
    calls closes the gap before it for the neighbour step."""
    while label_neighbours(starts, labels) + label_calls(starts, labels, calls):
        pass


def classify(starts, names, odyssey, calls,
             strings) -> tuple[Label, list[tuple[int, int]]]:
    """Every step for every start. ``names`` is ``addr -> (qualified, mangled)``."""
    labels, capcom = label_names(starts, names, odyssey)
    label_strings(starts, names, labels, strings)
    boundaries = label_regions(capcom, names, labels)
    label_inline(starts, labels, capcom)
    fill(starts, labels, calls)
    for addr in starts:
        labels.setdefault(addr, (UNKNOWN, "", "none"))
    return labels, boundaries


# --- data -----------------------------------------------------------------------------

DATA_PREFIX_RE = re.compile(r"^(vtable|typeinfo name|typeinfo|VTT|construction vtable"
                            r"|guard variable) for ")


def split_scope(name: str) -> list[str]:
    """``A::B<C::D>::f`` -> ``["A", "B<C::D>", "f"]``: ``::`` outside template brackets."""
    parts, depth, start, i = [], 0, 0, 0
    while i < len(name):
        ch = name[i]
        if ch in "<(":
            depth += 1
        elif ch in ">)":
            depth -= 1
        elif depth == 0 and name.startswith("::", i):
            parts.append(name[start:i])
            start = i + 2
            i += 1
        i += 1
    parts.append(name[start:])
    return parts


def scope_origins(labels: Label, names) -> dict[str, str]:
    """The origin most classified functions in each enclosing scope have, for every
    scope (``nEnemy``, ``nEnemy::cEm001``) of every function name."""
    votes = collections.defaultdict(collections.Counter)
    for addr, (origin, _, _) in labels.items():
        if origin == UNKNOWN:
            continue
        parts = split_scope(names.get(addr, ("", ""))[0])
        for i in range(1, len(parts)):
            votes["::".join(parts[:i])][origin] += 1
    return {scope: c.most_common(1)[0][0] for scope, c in votes.items()}


def classify_data(labels: Label, names, classes: list[dict], objects: list[dict]) -> Label:
    """A class's vtables take its constructor's origin. Another named object takes the
    origin most functions of its innermost known scope have (for ``vtable for X``, X
    itself), else its name's library."""
    scopes = scope_origins(labels, names)
    data = Label()
    for c in classes:
        origin = None
        for column in ("ctor", "new_instance"):
            if c.get(column) and labels.origin(int(c[column], 16)) not in (None, UNKNOWN):
                origin = labels.origin(int(c[column], 16))
                break
        for column in ("vtable", "mydti_vtable"):
            if c.get(column):
                data[int(c[column], 16)] = ((origin or UNKNOWN), "",
                                            "vtable" if origin else "none")
    for o in objects:
        addr = int(o["addr"], 16)
        if addr in data:
            continue
        name = o["demangled"] or o["name"]
        subject = DATA_PREFIX_RE.sub("", name)
        parts = split_scope(subject)
        # ``vtable for X`` belongs to X; ``X::member`` to X. A library name only takes
        # its own class's origin: outer scopes (``nn``) mix libraries.
        stop = len(parts) + 1 if subject != name else len(parts)
        lowest = stop - 1 if library_of_name(subject) else 1
        found = None
        for i in range(stop - 1, lowest - 1, -1):
            found = scopes.get("::".join(parts[:i]))
            if found:
                break
        if found:
            data[addr] = (found, "", "scope")
        elif library_of_name(subject):
            data[addr] = (library_of_name(subject), "", "name")
        else:
            data[addr] = (UNKNOWN, "", "none")
    return data


# --- review ---------------------------------------------------------------------------

def boundary_rows(starts, labels: Label, names) -> list[dict]:
    """Every change of origin between consecutive classified functions, address order,
    with the number of unknown functions between them."""
    rows = []
    prev = None
    open_between = 0
    for addr in starts:
        origin = labels.origin(addr)
        if origin in (None, UNKNOWN):
            open_between += 1
            continue
        if prev is not None and labels.origin(prev) != origin:
            rows.append({"before": f"{prev:08x}", "before_name": names[prev][0],
                         "before_origin": labels.origin(prev), "after": f"{addr:08x}",
                         "after_name": names[addr][0], "after_origin": origin,
                         "open_between": str(open_between)})
        prev = addr
        open_between = 0
    return rows


def holdout(starts, names, odyssey, calls, strings, frac: float,
            seed: int = 1) -> tuple[int, int, int]:
    """Hide ``frac`` of the step 1-5 labels, rerun steps 6-7.

    Returns ``(agreed, labelled again, hidden)``."""
    labels, capcom = label_names(starts, names, odyssey)
    label_strings(starts, names, labels, strings)
    label_regions(capcom, names, labels)
    label_inline(starts, labels, capcom)
    rng = random.Random(seed)
    hidden = {a: labels.pop(a) for a in sorted(labels) if rng.random() < frac}
    fill(starts, labels, calls)
    scored = [a for a in hidden if a in labels]
    agreed = sum(labels.origin(a) == hidden[a][0] for a in scored)
    return agreed, len(scored), len(hidden)


# --- output ---------------------------------------------------------------------------

def write_rows(path: Path, columns: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns, delimiter="\t", lineterminator="\n",
                           quoting=csv.QUOTE_NONE, escapechar="\\")
        w.writeheader()
        w.writerows(rows)


def label_rows(*tables: Label) -> list[dict]:
    rows = {}
    for table in tables:
        for addr, (origin, unit, evidence) in table.items():
            rows.setdefault(addr, {"addr": f"{addr:08x}", "origin": origin, "unit": unit,
                                   "evidence": evidence})
    return [rows[a] for a in sorted(rows)]


def summary(labels: Label, sizes: dict[int, int], names) -> str:
    by_origin = collections.Counter()
    bytes_by_origin = collections.Counter()
    by_evidence = collections.Counter()
    unnamed_open = unnamed = 0
    for addr, (origin, _, evidence) in labels.items():
        by_origin[origin] += 1
        bytes_by_origin[origin] += sizes.get(addr, 0)
        by_evidence[evidence] += 1
        if not has_usable_name(names.get(addr, ("", ""))[0]):
            unnamed += 1
            unnamed_open += origin == UNKNOWN
    lines = ["origin\tfunctions\tbytes"]
    lines += [f"{o}\t{by_origin[o]}\t{bytes_by_origin[o]}" for o in sorted(by_origin)]
    lines.append("evidence\tfunctions")
    lines += [f"{e}\t{by_evidence[e]}" for e in EVIDENCE if by_evidence[e]]
    lines.append(f"without a usable name: {unnamed}, still unknown: {unnamed_open}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--starts", type=Path, default=WORK / "starts" / "starts.tsv")
    ap.add_argument("--inventory", type=Path, default=WORK / "inventory" / "inventory.tsv")
    ap.add_argument("--symbols", type=Path, default=WORK / "symbols" / "mhgu_merged.tsv")
    ap.add_argument("--classes", type=Path, default=WORK / "symbols" / "classes_mhgu.tsv")
    ap.add_argument("--refs", type=Path,
                    default=WORK / "callgraph" / "mhgu-decomp" / "refs.tsv")
    ap.add_argument("--file-list", type=Path,
                    default=WORK / "ref" / "OdysseyDecomp" / "data" / "file_list.yml")
    ap.add_argument("-o", "--out", type=Path, default=WORK / "symbols" / "origin_mhgu.tsv")
    ap.add_argument("--boundaries", type=Path,
                    default=WORK / "symbols" / "origin_mhgu.boundaries.tsv")
    ap.add_argument("--holdout", type=float, default=0.0,
                    help="fraction of step 1-5 labels to hide and score (e.g. 0.2)")
    args = ap.parse_args(argv)

    starts = read_starts(args.starts)
    functions = read_functions(args.inventory)
    symbols = read_tsv(args.symbols)
    mangled = {int(r["addr"], 16): r["name"] for r in symbols
               if r["addr"] and r["type"] == "func"}
    names = {a: (functions.get(a, ("", 0))[0], mangled.get(a, "")) for a in starts}
    odyssey = lib_units.library_names(args.file_list) if args.file_list.exists() else {}
    if not odyssey:
        print(f"note: {args.file_list} not found; step 2 skipped", file=sys.stderr)
    calls, strings = read_refs(args.refs)

    labels, _ = classify(starts, names, odyssey, calls, strings)
    objects = [r for r in symbols if r["addr"] and r["type"] == "object"]
    data = classify_data(labels, names, read_tsv(args.classes), objects)
    write_rows(args.out, COLUMNS, label_rows(labels, data))
    write_rows(args.boundaries, BOUNDARY_COLUMNS, boundary_rows(starts, labels, names))

    print(summary(labels, {a: s for a, (_, s) in functions.items()}, names))
    data_origins = collections.Counter(o for o, _, _ in data.values())
    print("data\t" + "  ".join(f"{o} {n}" for o, n in sorted(data_origins.items())))
    if args.holdout:
        agreed, scored, hidden = holdout(starts, names, odyssey, calls, strings,
                                         args.holdout)
        print(f"holdout: {hidden} hidden, {scored} labelled again, {agreed} agree"
              f" ({100 * agreed / max(scored, 1):.1f}%)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
