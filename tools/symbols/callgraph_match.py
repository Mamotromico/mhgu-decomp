#!/usr/bin/env python3
"""Match functions between two builds by call graph, seeded with known pairs.

Inputs are ExportCallGraph.java output for each build (`funcs.tsv`, `refs.tsv`),
both builds' ExportDtiMap.java output, their symbol tables, and `join_dti.py`'s
`pairs.tsv` (vtable slot pairs).

Function seeds:
  vtable   mutually consistent vtable slot pairs (pairs.tsv)
  dti      newInstance() of classes paired by DTI name
  name     functions exported under the same mangled name by both builds
Data seeds: DTI objects, MyDTI and class vtables of paired classes, and data objects
exported under the same name by both builds.

Propagation, repeated until nothing changes. Each rule votes for candidate pairs:
  vtseg    class vtables of paired classes whose slot counts differ, cut into one
           segment per class of the inheritance chain (at the ancestors' slot counts,
           where both builds know them). A segment of the same length in both builds
           whose matched slots all agree pairs position by position.
  vtalign  the other segments, aligned like reference sequences (matched slots are
           the anchors). Both vote only for functions found in a similar number of
           vtable slots in each build.
  align    the ordered references of every matched pair are aligned on their
           agreeing tokens (matched functions and data, shared strings); unmatched
           references at the same position inside an aligned gap of equal length
           vote for each other (functions and data objects alike)
  unique   a token referenced by exactly one function in each build
  set      the same set of two or more tokens, unique in each build
  similar  mutual best Jaccard similarity of token sets (at least --similar, three
           shared tokens, and 0.2 ahead of the runner-up), among unmatched functions
  order    with --address-order only (builds of one lineage that keep the link order):
           between consecutive pairs of the longest address-increasing chain, a gap
           of equal function count on both sides, all unmatched and of near-equal
           sizes, pairs position by position
A function pair is accepted when each side is the other's clear favourite (at least
twice the votes of the runner-up), both are unmatched, and their sizes are compatible.

A final check, repeated until stable, drops a propagated pair (not a seed) with fewer
than STRONG_VOTES votes when at least MIN_NEIGHBOURS of its callers and callees are
paired and fewer than --min-agreement of them correspond (inconsistent neighbours;
0.5 by default, 0.2 suits builds from different compilers, whose inlining differs),
or when it rests on a single vote of a weak rule
(unique, set, similar, gap), the sizes differ by more than WEAK_MAX_RATIO and its
neighbours do not confirm it (at least 4 in 5 of MIN_NEIGHBOURS or more corresponding).

--holdout-frac F withholds a deterministic fraction F of the vtable seeds and scores
the result against them. Functions exported under the same name by both builds are
always scored.

Writes:
  <out>/matches.tsv  donor, target, source, round, votes, names, instruction counts
  <out>/data.tsv     paired data objects
  <out>/names.tsv    target address -> carried donor name

Output is derived from the game: write it under baserom/work/.
"""

import argparse
import bisect
import collections
import csv
import difflib
import pathlib
import re
import sys

csv.field_size_limit(1 << 24)

GOOD_STR = re.compile(r"[ -~]{4,}")
MAX_ORDER_GAP = 64
MIN_NEIGHBOURS = 3
WEAK_RULES = {"unique", "set", "similar", "gap"}
WEAK_MAX_RATIO = 2.0
STRONG_VOTES = 3   # pairs with this many votes are not dropped for their neighbours


def read_tsv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))


def load_symbols(path):
    """(functions, data): address (Thumb bit cleared) -> (mangled, demangled)."""
    funcs, data = {}, {}
    for r in read_tsv(path):
        if not r.get("addr"):
            continue
        if "kind" in r:  # cro_symbols.py: the static module's exports
            if r["kind"] != "export" or r["module"] != "static":
                continue
            table = funcs if r["seg_type"] == "text" else data
        elif "seg_type" in r:  # cro_link.py labels.tsv: every module, linked addresses
            if r["name"] == "nnroControlObject_":
                continue
            table = funcs if r["seg_type"] == "text" else data
        else:  # nso_dynsym.py
            if r.get("defined") != "1" or r.get("type") not in ("func", "object"):
                continue
            table = funcs if r["type"] == "func" else data
        table.setdefault(int(r["addr"], 16) & ~1, (r["name"], r["demangled"]))
    return funcs, data


class Build:
    def __init__(self, cg_dir, dti_dir, symbols):
        self.ninstr, self.thunk = {}, {}
        for r in read_tsv(cg_dir / "funcs.tsv"):
            self.ninstr[int(r["entry"], 16)] = int(r["instructions"])
            if r["thunk"]:
                self.thunk[int(r["entry"], 16)] = int(r["thunk"], 16)
        self.seq = collections.defaultdict(list)  # entry -> [(kind, value)]
        for r in read_tsv(cg_dir / "refs.tsv"):
            kind = r["kind"]
            if kind == "str":
                if not GOOD_STR.search(r["text"]):
                    continue
                val = r["text"]
            else:
                val = int(r["target"], 16)
                if kind in ("call", "tail", "fptr"):
                    kind = "func"
            self.seq[int(r["entry"], 16)].append((kind, val))
        self.collapse_forwarders()
        self.names, self.data_names = load_symbols(symbols)
        self.dti = read_tsv(dti_dir / "dti.tsv")
        self.slots = collections.defaultdict(list)  # DTI address -> class vtable slots
        for r in read_tsv(dti_dir / "dti_vtables.tsv"):
            self.slots[r["dti"]].append(("func", int(r["target"], 16) & ~1))

    def collapse_forwarders(self):
        """Replaces references to thunks and veneers (tiny functions that only reach
        one other function, such as armcc's import stubs) with their target."""
        fwd = {a: t for a, t in self.thunk.items() if t != a}
        for a, s in self.seq.items():
            if self.ninstr.get(a, 99) <= 3 and len(s) == 1 and s[0][0] == "func" and s[0][1] != a:
                fwd[a] = s[0][1]
        for a in list(fwd):
            seen = {a}
            while fwd[a] in fwd and fwd[a] not in seen:
                seen.add(fwd[a])
                fwd[a] = fwd[fwd[a]]
        self.forwarders = fwd
        for a, s in self.seq.items():
            if a not in fwd:
                self.seq[a] = [(k, fwd.get(v, v)) if k == "func" else (k, v) for k, v in s]

    def name(self, a):
        n = self.names.get(a)
        return n[0] if n else ""


def dti_keys(rows):
    by_dti = {r["dti"]: r for r in rows}
    dup = collections.Counter(r["name"] for r in rows)
    out = {}
    for r in rows:
        parent = by_dti.get(r["parent_dti"], {}).get("name", r["parent_name"])
        out[r["name"] if dup[r["name"]] == 1 else f"{r['name']}|{parent}"] = r
    return out


def hexint(s):
    return int(s, 16) & ~1 if s else None


def held_out(a, frac):
    return frac > 0 and ((a * 2654435761) >> 7) % 1000 < frac * 1000


def favourite(c):
    """The clear winner of a vote Counter, or None."""
    top = c.most_common(2)
    if len(top) == 1 or top[0][1] >= 2 * top[1][1]:
        return top[0][0]
    return None


class Matcher:
    def __init__(self, d, t, max_ratio, fuzzy):
        self.d, self.t = d, t
        self.max_ratio = max_ratio
        self.fuzzy = fuzzy
        self.d2t, self.t2d, self.source = {}, {}, {}
        self.data_d2t, self.data_t2d = {}, {}
        self.vtables = []  # (donor slots, target slots) of paired classes, slot counts differ
        self.dfreq, self.tfreq = collections.Counter(), collections.Counter()
        self.rejected = collections.Counter()
        self.address_order = False

    def size_ok(self, a, b):
        x, y = self.d.ninstr[a], self.t.ninstr[b]
        if min(x, y) < 8:
            return max(x, y) <= 8 * self.max_ratio
        return max(x, y) <= self.max_ratio * min(x, y)

    def segments(self, key, dk, tk):
        """Both vtables of a paired class, cut at the slot counts of the ancestors
        whose vtables both builds know: the slots each class of the chain adds."""
        dkey = {r["dti"]: k for k, r in dk.items()}
        ds, ts = self.d.slots[dk[key]["dti"]], self.t.slots[tk[key]["dti"]]
        cuts = []
        r = dk[key]
        while r["parent_dti"] in dkey:
            k = dkey[r["parent_dti"]]
            r = dk[k]
            if k in tk:
                a, b = len(self.d.slots.get(r["dti"], ())), len(self.t.slots.get(tk[k]["dti"], ()))
                if a and b:
                    cuts.append((a, b))
        out, pa, pb = [], 0, 0
        for a, b in reversed(cuts):  # root first; keep only cuts that advance both sides
            if pa < a < len(ds) and pb < b < len(ts) or (a == pa and b == pb):
                if (a, b) != (pa, pb):
                    out.append((ds[pa:a], ts[pb:b]))
                pa, pb = a, b
        out.append((ds[pa:], ts[pb:]))
        return out

    def vtable_votes(self, ds, ts, vote, vote_data):
        """Positional pairs for a same-length segment whose matched slots agree;
        otherwise anchored alignment."""
        if len(ds) == len(ts):
            ok = True
            for (_, x), (_, y) in zip(ds, ts):
                kx, ky = x in self.d2t, y in self.t2d
                if (kx or ky) and self.d2t.get(x) != y:
                    ok = False
                    break
            if ok:
                for (_, x), (_, y) in zip(ds, ts):
                    if x not in self.d2t:
                        vote(x, y, "vtseg")
                return
        self.align_seqs(ds, ts, vote, vote_data, "vtalign")

    def slot_freq_ok(self, a, b):
        """Vtable alignment only pairs functions found in a similar number of slots."""
        x, y = self.dfreq[a], self.tfreq[b]
        return max(x, y) <= 4 * min(x, y) + 8

    def accept(self, a, b, src, rnd, votes=0):
        self.d2t[a], self.t2d[b] = b, a
        self.source[a] = (src, rnd, votes)

    def accept_data(self, a, b):
        if a not in self.data_d2t and b not in self.data_t2d:
            self.data_d2t[a], self.data_t2d[b] = b, a
            return True
        return False

    def seed(self, pairs_path, use_names, holdout_frac):
        added = collections.Counter()
        truth = {}
        for r in read_tsv(pairs_path):
            a, b = int(r["donor"], 16), int(r["target"], 16)
            if r["consistent"] != "1" or a not in self.d.ninstr or b not in self.t.ninstr:
                continue
            if held_out(a, holdout_frac):
                truth[a] = b
                continue
            self.accept(a, b, "vtable", 0)
            added["vtable"] += 1
        dk, tk = dti_keys(self.d.dti), dti_keys(self.t.dti)
        self.vtables = []
        for key in dk.keys() & tk.keys():
            ds, ts = self.d.slots.get(dk[key]["dti"]), self.t.slots.get(tk[key]["dti"])
            if ds and ts and len(ds) != len(ts):
                self.vtables.extend(self.segments(key, dk, tk))
                added["vtable_align"] += 1
        added["vtable_segments"] = len(self.vtables)
        # How many vtable slots hold each function. Switch folds identical functions
        # (one trivial body fills hundreds of slots); armcc does not.
        self.dfreq = collections.Counter(f for s in self.d.slots.values() for _, f in s)
        self.tfreq = collections.Counter(f for s in self.t.slots.values() for _, f in s)
        for key in dk.keys() & tk.keys():
            for col in ("dti", "mydti_vtable", "vtable"):
                a, b = hexint(dk[key][col]), hexint(tk[key][col])
                if a is not None and b is not None:
                    added["data_dti"] += self.accept_data(a, b)
        # Per-class functions recorded by ExportDtiMap. A pair is taken only when both
        # sides are unambiguous (shared constructors, e.g. of templated classes, are not).
        for col, src in (("new_instance", "dti"), ("ctor", "ctor"), ("init_func", "dti_init")):
            cand = collections.defaultdict(set)
            for key in dk.keys() & tk.keys():
                a, b = hexint(dk[key].get(col)), hexint(tk[key].get(col))
                if a and b:
                    cand[a].add(b)
            back = collections.Counter(b for bs in cand.values() for b in bs)
            for a, bs in cand.items():
                b = next(iter(bs))
                if (len(bs) == 1 and back[b] == 1 and a not in self.d2t and b not in self.t2d
                        and a not in truth and a in self.d.ninstr and b in self.t.ninstr):
                    self.accept(a, b, src, 0)
                    added[src] += 1
        by_name = {n[0]: a for a, n in self.t.data_names.items()}
        for a, n in self.d.data_names.items():
            b = by_name.get(n[0])
            if b is not None:
                added["data_name"] += self.accept_data(a, b)
        if use_names:
            by_name = {n[0]: a for a, n in self.t.names.items()}
            for a, n in self.d.names.items():
                b = by_name.get(n[0])
                if b is not None and a not in self.d2t and b not in self.t2d:
                    self.accept(a, b, "name", 0)
                    added["name"] += 1
        return added, truth

    # -- tokens --------------------------------------------------------------
    def dtok(self, kind, v):
        if kind == "str":
            return ("S", v)
        b = (self.d2t if kind == "func" else self.data_d2t).get(v)
        return (kind, b) if b is not None else None

    def ttok(self, kind, v):
        if kind == "str":
            return ("S", v)
        known = self.t2d if kind == "func" else self.data_t2d
        return (kind, v) if v in known else None

    def align(self, a, b, vote, vote_data):
        self.align_seqs(self.d.seq.get(a, []), self.t.seq.get(b, []), vote, vote_data)

    def align_seqs(self, sa, sb, vote, vote_data, src="align", gap=None):
        """Pair unknowns inside equal-length gaps between anchors; report the
        unknown functions of every other gap to `gap(donor set, target set)`."""
        if not sa or not sb:
            return
        ta = [self.dtok(k, v) or ("?", k, v) for k, v in sa]
        tb = [self.ttok(k, v) or ("!", k, v) for k, v in sb]
        sm = difflib.SequenceMatcher(None, ta, tb, autojunk=False)
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            if op == "equal":
                continue
            if op == "replace" and i2 - i1 == j2 - j1:
                for x, y in zip(ta[i1:i2], tb[j1:j2]):
                    if x[0] == "?" and y[0] == "!" and x[1] == y[1]:
                        (vote if x[1] == "func" else vote_data)(x[2], y[2], src)
            elif gap is not None:
                gap({x[2] for x in ta[i1:i2] if x[0] == "?" and x[1] == "func"},
                    {y[2] for y in tb[j1:j2] if y[0] == "!" and y[1] == "func"})

    def features(self, a, b_side):
        seq = (self.t if b_side else self.d).seq.get(a, [])
        tok = self.ttok if b_side else self.dtok
        return {x for x in (tok(k, v) for k, v in seq) if x}

    def unique(self, vote):
        fd, ft = collections.defaultdict(set), collections.defaultdict(set)
        sd, st = collections.defaultdict(set), collections.defaultdict(set)
        for a in self.d.seq:
            fs = self.features(a, False)
            for x in fs:
                fd[x].add(a)
            if len(fs) >= 2:
                sd[frozenset(fs)].add(a)
        for b in self.t.seq:
            fs = self.features(b, True)
            for x in fs:
                ft[x].add(b)
            if len(fs) >= 2:
                st[frozenset(fs)].add(b)
        for idx_d, idx_t, src in ((fd, ft, "unique"), (sd, st, "set")):
            for key, us in idx_d.items():
                vs = idx_t.get(key)
                if vs and len(us) == 1 and len(vs) == 1:
                    vote(next(iter(us)), next(iter(vs)), src)
        if self.fuzzy:
            self.similar(fd, ft, vote)

    def similar(self, fd, ft, vote):
        """Vote for the clearly most similar unmatched function by anchored references."""
        fs_d = collections.defaultdict(set)
        fs_t = collections.defaultdict(set)
        for x, us in fd.items():
            for a in us:
                if a not in self.d2t:
                    fs_d[a].add(x)
        for x, vs in ft.items():
            for b in vs:
                if b not in self.t2d:
                    fs_t[b].add(x)

        def best(fs, other_fs, index):
            out = {}
            for a, fa in fs.items():
                if len(fa) < 3:
                    continue
                hits = collections.Counter()
                for x in fa:
                    vs = index.get(x, ())
                    if len(vs) <= 64:
                        for b in vs:
                            if b in other_fs:
                                hits[b] += 1
                scored = sorted(((n / len(fa | other_fs[b]), n, b) for b, n in hits.items() if n >= 3),
                                reverse=True)
                if not scored:
                    continue
                j, n, b = scored[0]
                if j >= self.fuzzy and (len(scored) == 1 or j - scored[1][0] >= 0.2):
                    out[a] = b
            return out

        fwd = best(fs_d, fs_t, ft)
        back = best(fs_t, fs_d, fd)
        for a, b in fwd.items():
            if back.get(b) == a:
                vote(a, b, "similar")

    def order_chain(self):
        """The longest chain of pairs increasing in both builds' addresses."""
        pairs = sorted(self.d2t.items())
        tails, tail_idx, prev = [], [], [-1] * len(pairs)
        for i, (_, b) in enumerate(pairs):
            k = bisect.bisect_left(tails, b)
            if k == len(tails):
                tails.append(b)
                tail_idx.append(i)
            else:
                tails[k], tail_idx[k] = b, i
            prev[i] = tail_idx[k - 1] if k else -1
        chain, i = [], tail_idx[-1] if tail_idx else -1
        while i >= 0:
            chain.append(pairs[i])
            i = prev[i]
        return chain[::-1]

    def order_votes(self, vote):
        """Same-lineage builds keep their link order: between consecutive pairs of the
        increasing chain, a gap with as many functions on each side, all unmatched and
        of near-equal sizes, pairs position by position."""
        if not hasattr(self, "_dsorted"):
            self._dsorted, self._tsorted = sorted(self.d.ninstr), sorted(self.t.ninstr)
        ds, ts = self._dsorted, self._tsorted
        chain = self.order_chain()
        for (a1, b1), (a2, b2) in zip(chain, chain[1:]):
            us = ds[bisect.bisect_right(ds, a1):bisect.bisect_left(ds, a2)]
            vs = ts[bisect.bisect_right(ts, b1):bisect.bisect_left(ts, b2)]
            if not us or len(us) != len(vs) or len(us) > MAX_ORDER_GAP:
                continue
            if any(x in self.d2t for x in us) or any(y in self.t2d for y in vs):
                continue
            if all(self.order_size_ok(x, y) for x, y in zip(us, vs)):
                for x, y in zip(us, vs):
                    vote(x, y, "order")

    def order_size_ok(self, a, b):
        x, y = self.d.ninstr[a], self.t.ninstr[b]
        return abs(x - y) <= 2 or max(x, y) <= 1.25 * min(x, y)

    def neighbours(self, build):
        """(callees, callers) of every function, by the collapsed reference sequences."""
        callees = {a: {v for k, v in s if k == "func"} for a, s in build.seq.items()}
        callers = collections.defaultdict(set)
        for a, vs in callees.items():
            for v in vs:
                callers[v].add(a)
        return callees, callers

    def verify(self, seeds=("vtable", "dti", "name"), size=True, min_agree=0.5):
        """Drops inconsistent or weakly supported propagated pairs; returns {reason: n}."""
        dce, dca = self.neighbours(self.d)
        tce, tca = self.neighbours(self.t)
        dropped = collections.Counter()
        while True:
            bad = []
            for a, b in self.d2t.items():
                src, _, votes = self.source[a]
                if src in seeds:
                    continue
                n = hit = 0
                for dn, tn in ((dce, tce), (dca, tca)):
                    for v in dn.get(a, ()):
                        if v in self.d2t and v != a:
                            n += 1
                            hit += self.d2t[v] in tn.get(b, ())
                if votes < STRONG_VOTES and n >= MIN_NEIGHBOURS and hit < min_agree * n:
                    bad.append((a, "neighbours"))
                    continue
                x, y = self.d.ninstr[a], self.t.ninstr[b]
                confirmed = n >= MIN_NEIGHBOURS and 5 * hit >= 4 * n
                if (size and src in WEAK_RULES and votes <= 1 and not confirmed
                        and max(x, y) > WEAK_MAX_RATIO * max(1, min(x, y))):
                    bad.append((a, "weak size"))
            if not bad:
                return dropped
            for a, why in bad:
                b = self.d2t.pop(a)
                del self.t2d[b]
                self.source.pop(a)
                dropped[why] += 1

    def run(self, max_rounds):
        for rnd in range(1, max_rounds + 1):
            fwd = collections.defaultdict(collections.Counter)
            back = collections.defaultdict(collections.Counter)
            dfwd = collections.defaultdict(collections.Counter)
            dback = collections.defaultdict(collections.Counter)
            why = {}

            def vote(a, b, src):
                if a in self.d2t or b in self.t2d or a not in self.d.ninstr or b not in self.t.ninstr:
                    return
                fwd[a][b] += 1
                back[b][a] += 1
                why.setdefault((a, b), collections.Counter())[src] += 1

            def vote_data(a, b, src):
                if a in self.data_d2t or b in self.data_t2d:
                    return
                dfwd[a][b] += 1
                dback[b][a] += 1

            # gap rule: an unknown's candidates are the unknowns in the matching gap
            # of each paired caller; intersect over callers (and the reverse).
            gd, gt = {}, {}

            def gap(us, vs):
                if not us or not vs:
                    return
                for x in us:
                    gd[x] = gd[x] & vs if x in gd else set(vs)
                for y in vs:
                    gt[y] = gt[y] & us if y in gt else set(us)

            for a, b in list(self.d2t.items()):
                self.align_seqs(self.d.seq.get(a, []), self.t.seq.get(b, []), vote, vote_data,
                                gap=gap)
            def vt_vote(a, b, src):
                if self.slot_freq_ok(a, b):
                    vote(a, b, src)

            for ds, ts in self.vtables:
                self.vtable_votes(ds, ts, vt_vote, vote_data)
            for x, ys in gd.items():
                if len(ys) == 1:
                    y = next(iter(ys))
                    if gt.get(y) == {x}:
                        vote(x, y, "gap")
            self.unique(vote)
            if self.address_order:
                self.order_votes(vote)
            new = 0
            for a, c in fwd.items():
                b = favourite(c)
                if b is None or favourite(back[b]) != a:
                    self.rejected["ambiguous"] += 1
                    continue
                if not self.size_ok(a, b):
                    self.rejected["size"] += 1
                    continue
                src = why[(a, b)].most_common(1)[0][0]
                self.accept(a, b, src, rnd, c[b])
                new += 1
            newd = 0
            for a, c in dfwd.items():
                b = favourite(c)
                if b is not None and favourite(dback[b]) == a:
                    newd += self.accept_data(a, b)
            print(f"round {rnd}: +{new} functions (total {len(self.d2t)}), "
                  f"+{newd} data (total {len(self.data_d2t)})", file=sys.stderr)
            if not new and not newd:
                break


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--donor-cg", type=pathlib.Path, required=True)
    ap.add_argument("--target-cg", type=pathlib.Path, required=True)
    ap.add_argument("--donor-dti", type=pathlib.Path, required=True)
    ap.add_argument("--target-dti", type=pathlib.Path, required=True)
    ap.add_argument("--donor-symbols", type=pathlib.Path, required=True)
    ap.add_argument("--target-symbols", type=pathlib.Path, required=True)
    ap.add_argument("--pairs", type=pathlib.Path, required=True, help="join_dti.py pairs.tsv")
    ap.add_argument("--holdout-frac", type=float, default=0.0,
                    help="withhold this fraction of the vtable seeds and score against it")
    ap.add_argument("--no-name-seeds", action="store_true",
                    help="do not seed functions exported under the same name")
    ap.add_argument("--max-ratio", type=float, default=4.0,
                    help="largest allowed instruction-count ratio between paired functions")
    ap.add_argument("--similar", type=float, default=0.3,
                    help="least Jaccard similarity for the similar rule (0 disables it)")
    ap.add_argument("--max-rounds", type=int, default=50)
    ap.add_argument("--address-order", action="store_true",
                    help="enable the order rule (builds of the same lineage and link order)")
    ap.add_argument("--verify", choices=("all", "neighbours", "off"), default="all",
                    help="final check: neighbour consistency and weak-vote size (all), "
                         "neighbour consistency only, or none")
    ap.add_argument("--min-agreement", type=float, default=0.5,
                    help="least share of paired neighbours that must correspond (verification)")
    ap.add_argument("-o", "--out", type=pathlib.Path, required=True)
    args = ap.parse_args()

    d = Build(args.donor_cg, args.donor_dti, args.donor_symbols)
    t = Build(args.target_cg, args.target_dti, args.target_symbols)
    m = Matcher(d, t, args.max_ratio, args.similar)
    m.address_order = args.address_order
    added, truth = m.seed(args.pairs, not args.no_name_seeds, args.holdout_frac)
    print("seeds:", dict(added), file=sys.stderr)
    m.run(args.max_rounds)
    print("rejected:", dict(m.rejected), file=sys.stderr)
    if args.verify != "off":
        print("dropped by verification:", dict(m.verify(size=args.verify == "all", min_agree=args.min_agreement)), file=sys.stderr)

    # Scoring: held-out vtable pairs, and functions both builds export by name.
    tn = {n[0]: b for b, n in t.names.items()}
    for a, n in d.names.items():
        if n[0] in tn and m.source.get(a, ("",))[0] != "name":
            truth.setdefault(a, tn[n[0]])
    truth_t = {b: a for a, b in truth.items()}
    by_src = collections.defaultdict(collections.Counter)
    for a, b in truth.items():
        got = m.d2t.get(a)
        src = m.source[a][0] if got is not None else "-"
        by_src[src]["correct" if got == b else "unmatched" if got is None else "wrong"] += 1
    for b, a in truth_t.items():  # the true target taken by another donor function
        got = m.t2d.get(b)
        if got is not None and got != a and a not in m.d2t:
            by_src[m.source[got][0]]["wrong"] += 1
    print(f"scored against {len(truth)} known pairs:", file=sys.stderr)
    for src, c in sorted(by_src.items()):
        print(f"  {src}: {dict(c)}", file=sys.stderr)
    srcs = collections.Counter(s[0] for s in m.source.values())
    print("pairs by source:", dict(srcs), file=sys.stderr)

    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "matches.tsv").open("w") as f:
        f.write("donor\ttarget\tsource\tround\tvotes\tdonor_name\ttarget_name\t"
                "donor_instr\ttarget_instr\n")
        for a, b in sorted(m.d2t.items()):
            src, rnd, votes = m.source[a]
            f.write(f"{a:08x}\t{b:08x}\t{src}\t{rnd}\t{votes}\t{d.name(a)}\t{t.name(b)}\t"
                    f"{d.ninstr[a]}\t{t.ninstr[b]}\n")
    with (args.out / "data.tsv").open("w") as f:
        f.write("donor\ttarget\tdonor_name\ttarget_name\n")
        for a, b in sorted(m.data_d2t.items()):
            dn, tn_ = d.data_names.get(a, ("",))[0], t.data_names.get(b, ("",))[0]
            f.write(f"{a:08x}\t{b:08x}\t{dn}\t{tn_}\n")
    counts = collections.Counter()
    with (args.out / "names.tsv").open("w") as f:
        f.write("addr\tname\tdemangled\tstatus\texisting\tdonor\tsource\tround\tvotes\n")
        for a, b in sorted(m.d2t.items(), key=lambda p: p[1]):
            n = d.names.get(a)
            if not n:
                continue
            ex = t.name(b)
            status = "new" if not ex else "agrees" if ex == n[0] else "disagrees"
            counts[status] += 1
            src, rnd, votes = m.source[a]
            f.write(f"{b:08x}\t{n[0]}\t{n[1]}\t{status}\t{ex}\t{a:08x}\t{src}\t{rnd}\t{votes}\n")
    print(f"pairs: {len(m.d2t)} functions, {len(m.data_d2t)} data; "
          f"donor names carried: {dict(counts)} -> {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
