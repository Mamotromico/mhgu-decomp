#!/usr/bin/env python3
"""Carry donor function names to a target build through DTI vtable slots.

Both builds are described by ExportDtiMap.java output (`dti.tsv`,
`dti_vtables.tsv`). Classes are paired by DTI name string, disambiguated by the
parent's name when a name repeats. For each paired class whose vtables have the same
slot count, slot i of the donor vtable names slot i of the target vtable, using the
donor's symbol table (`cro_symbols.py` or `nso_dynsym.py` output).

A target function appears in many vtables (inherited slots), so every pairing is a
vote; a function whose votes disagree is reported as a conflict, not named.

Writes:
  <out>/classes.tsv  class pairing and slot-count agreement
  <out>/names.tsv    target address -> carried name, with vote counts
  <out>/pairs.tsv    every donor function -> target function slot pairing, with votes

Output is derived from the game: write it under baserom/work/.
"""

import argparse
import collections
import csv
import pathlib
import sys


def read_tsv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def load_build(dti_dir):
    dtis = read_tsv(dti_dir / "dti.tsv")
    by_dti = {r["dti"]: r for r in dtis}
    slots = collections.defaultdict(list)
    for r in read_tsv(dti_dir / "dti_vtables.tsv"):
        slots[r["dti"]].append(int(r["target"], 16))
    classes = {}
    dup = collections.Counter(r["name"] for r in dtis)
    for r in dtis:
        parent = by_dti.get(r["parent_dti"], {}).get("name", r["parent_name"])
        key = r["name"] if dup[r["name"]] == 1 else f"{r['name']}|{parent}"
        classes[key] = {"row": r, "parent": parent, "slots": slots.get(r["dti"], [])}
    return classes


def load_names(path):
    """address (Thumb bit cleared) -> (mangled, demangled) for defined functions."""
    names = {}
    for r in read_tsv(path):
        if "kind" in r:  # cro_symbols.py: static-module text exports only
            if r["kind"] != "export" or r["module"] != "static" or r["seg_type"] != "text":
                continue
        elif r.get("defined") != "1" or r.get("type") != "func":  # nso_dynsym.py
            continue
        if not r.get("addr"):
            continue
        names.setdefault(int(r["addr"], 16) & ~1, (r["name"], r["demangled"]))
    return names


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--donor-dti", type=pathlib.Path, required=True)
    ap.add_argument("--donor-symbols", type=pathlib.Path, required=True)
    ap.add_argument("--target-dti", type=pathlib.Path, required=True)
    ap.add_argument("--target-symbols", type=pathlib.Path,
                    help="target symbol table, to skip already-named functions and check agreement")
    ap.add_argument("-o", "--out", type=pathlib.Path, required=True)
    args = ap.parse_args()

    donor, target = load_build(args.donor_dti), load_build(args.target_dti)
    dnames = load_names(args.donor_symbols)
    tnames = load_names(args.target_symbols) if args.target_symbols else {}

    votes = collections.defaultdict(collections.Counter)
    pair_votes = collections.Counter()
    via = collections.defaultdict(set)
    class_rows = []
    stats = collections.Counter()
    for key in sorted(set(donor) | set(target)):
        d, t = donor.get(key), target.get(key)
        status = ("both" if d and t else "donor_only" if d else "target_only")
        nd = len(d["slots"]) if d else 0
        nt = len(t["slots"]) if t else 0
        if d and t:
            status = "same_slots" if nd == nt and nd else "slot_mismatch" if nd and nt else "no_vtable"
            if status == "same_slots":
                for i, (ds, ts) in enumerate(zip(d["slots"], t["slots"])):
                    pair_votes[(ds & ~1, ts & ~1)] += 1
                    n = dnames.get(ds & ~1)
                    if n:
                        votes[ts & ~1][n] += 1
                        via[ts & ~1].add(f"{key}[{i}]")
        stats[status] += 1
        class_rows.append([key, status, str(nd), str(nt),
                           d["row"]["size"] if d else "", t["row"]["size"] if t else ""])

    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "classes.tsv").open("w") as f:
        f.write("class\tstatus\tdonor_slots\ttarget_slots\tdonor_size\ttarget_size\n")
        for r in class_rows:
            f.write("\t".join(r) + "\n")

    named = conflicts = agree = disagree = 0
    with (args.out / "names.tsv").open("w") as f:
        f.write("addr\tname\tdemangled\tvotes\ttotal_votes\tstatus\texisting\texample\n")
        for addr in sorted(votes):
            c = votes[addr]
            (best, n), total = c.most_common(1)[0], sum(c.values())
            existing = tnames.get(addr)
            if existing:
                status = "agrees" if existing[0] == best[0] else "disagrees"
                agree += status == "agrees"
                disagree += status == "disagrees"
            elif len(c) > 1:
                status = "conflict"
                conflicts += 1
            else:
                status = "new"
                named += 1
            f.write("\t".join([f"{addr:08x}", best[0], best[1], str(n), str(total), status,
                               existing[0] if existing else "", sorted(via[addr])[0]]) + "\n")

    by_donor = collections.defaultdict(set)
    by_target = collections.defaultdict(set)
    for ds, ts in pair_votes:
        by_donor[ds].add(ts)
        by_target[ts].add(ds)
    with (args.out / "pairs.tsv").open("w") as f:
        f.write("donor\ttarget\tvotes\tconsistent\n")
        for (ds, ts), n in sorted(pair_votes.items()):
            ok = len(by_donor[ds]) == 1 and len(by_target[ts]) == 1
            f.write(f"{ds:08x}\t{ts:08x}\t{n}\t{int(ok)}\n")

    print("classes:", dict(stats))
    print(f"target functions named: {named} new, {conflicts} conflicts; "
          f"already named: {agree} agree, {disagree} disagree -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
