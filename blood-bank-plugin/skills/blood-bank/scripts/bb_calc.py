#!/usr/bin/env python3
"""Blood bank calculators. Educational aid: verify every result against local SOP."""
import argparse, csv, math, sys
from math import comb

RBC = {"O": ["O"], "A": ["A", "O"], "B": ["B", "O"], "AB": ["AB", "A", "B", "O"]}
PLASMA = {"O": ["O", "A", "B", "AB"], "A": ["A", "AB"], "B": ["B", "AB"], "AB": ["AB"]}
PAIRS = [("C", "c"), ("E", "e"), ("K", "k"), ("Fya", "Fyb"), ("Jka", "Jkb"), ("M", "N"), ("S", "s")]
PARTNER = {a: b for p in PAIRS for a, b in (p, p[::-1])}


def compat(recipient):
    parts = recipient.replace("+", " pos").replace("-", " neg").split()
    if len(parts) != 2 or parts[0].upper() not in RBC or parts[1].lower() not in ("pos", "neg"):
        raise ValueError('recipient must look like "A neg" or "O+"')
    abo, rh = parts[0].upper(), parts[1].lower()
    rhs = ["neg"] if rh == "neg" else ["pos", "neg"]
    return [f"{g} {r}" for g in RBC[abo] for r in rhs], PLASMA[abo]


def rhig(percent, maternal_ml=5000):
    if not 0 <= percent <= 100 or maternal_ml <= 0:
        raise ValueError("fetal percent must be 0-100 and maternal volume positive")
    ml = percent / 100 * maternal_ml
    raw = ml / 30
    return ml, raw, math.floor(raw + 0.5 + 1e-9) + 1


def units(need, freqs):
    if need < 1 or any(not 0 < f <= 1 for f in freqs):
        raise ValueError("need >= 1 and antigen-negative frequencies in (0,1]")
    p = math.prod(freqs)
    return p, math.ceil(need / p - 1e-9)


def cci(pre, post, bsa, dose):
    if bsa <= 0 or dose <= 0 or min(pre, post) < 0:
        raise ValueError("bsa and dose must be positive")
    if post < 1000:
        raise ValueError("counts are per uL, e.g. 25000 not 25")
    return (post - pre) * bsa / dose


def cryo(weight, hct, current, target, per_unit=250, ml_kg=70):
    if not 1 < hct < 100 or weight <= 0 or per_unit <= 0:
        raise ValueError("hct in percent (e.g. 30); weight positive")
    pv = weight * ml_kg * (1 - hct / 100)
    mg = max(0, target - current) * pv / 100
    return pv, mg, math.ceil(mg / per_unit - 1e-9)


def fisher(a, b, c, d):
    """One-sided P of a pattern at least this strong. a=Ag+/rx+ b=Ag+/rx- c=Ag-/rx+ d=Ag-/rx-"""
    n, pos, rx = a + b + c + d, a + b, a + c
    return sum(comb(pos, k) * comb(n - pos, rx - k)
               for k in range(a, min(pos, rx) + 1)) / comb(n, rx)


def panel(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    if not rows or not {"cell", "result"} <= set(rows[0]):
        raise ValueError("CSV needs columns: cell, <antigens...>, result")
    ags = [c for c in rows[0] if c not in ("cell", "result")]
    for r in rows:
        r["result"] = (r["result"] or "").strip().lower().rstrip("+")
        if r["result"] not in ("0", "w", "1", "2", "3", "4"):
            raise ValueError(f"cell {r['cell']}: bad result {r['result']!r} (hemolysis: enter as 4)")
        for a in ags:
            r[a] = (r[a] or "").strip()
            if r[a] not in ("0", "1"):
                raise ValueError(f"cell {r['cell']}: {a} must be 0 or 1")
    out = {"excluded": [], "weak_exclusion": [], "candidates": []}
    for ag in ags:
        neg_pos = [r for r in rows if r[ag] == "1" and r["result"] == "0"]
        other = PARTNER.get(ag)
        # Dosage systems need a homozygous nonreactive cell; if the partner is untyped, zygosity is unknown.
        full = [r for r in neg_pos if other is None or (other in ags and r[other] == "0")]
        if full:
            out["excluded"].append(ag)
            continue
        if neg_pos:
            out["weak_exclusion"].append(ag)
        a = sum(r[ag] == "1" and r["result"] != "0" for r in rows)
        c = sum(r[ag] == "0" and r["result"] != "0" for r in rows)
        d = sum(r[ag] == "0" and r["result"] == "0" for r in rows)
        out["candidates"].append((ag, a, len(neg_pos), c, d, fisher(a, len(neg_pos), c, d)))
    out["candidates"].sort(key=lambda x: (x[2] + x[3], x[5]))
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    s = p.add_subparsers(dest="cmd", required=True)
    q = s.add_parser("compat"); q.add_argument("--recipient", required=True)
    q = s.add_parser("rhig"); q.add_argument("--fetal-percent", type=float, required=True)
    q.add_argument("--maternal-ml", type=float, default=5000)
    q = s.add_parser("units"); q.add_argument("--need", type=int, required=True)
    q.add_argument("--negative", type=float, nargs="+", required=True)
    q = s.add_parser("cci")
    for a in ("pre", "post", "bsa", "dose"): q.add_argument("--" + a, type=float, required=True)
    q = s.add_parser("cryo")
    for a in ("weight", "hct", "current", "target"): q.add_argument("--" + a, type=float, required=True)
    q.add_argument("--per-unit", type=float, default=250)
    q = s.add_parser("panel"); q.add_argument("csv")
    a = p.parse_args()
    try:
        if a.cmd == "compat":
            r, pl = compat(a.recipient)
            print("RBC:", ", ".join(r)); print("Plasma (ABO):", ", ".join(pl))
        elif a.cmd == "rhig":
            ml, raw, v = rhig(a.fetal_percent, a.maternal_ml)
            print(f"Fetal whole blood = {ml:.1f} mL; /30 = {raw:.2f}; round, +1 -> {v} x 300 ug")
        elif a.cmd == "units":
            pr, n = units(a.need, a.negative)
            print(f"P(unit negative for all) = {pr:.3f}; type about {n} ABO-compatible units (average)")
        elif a.cmd == "cci":
            v = cci(a.pre, a.post, a.bsa, a.dose)
            print(f"CCI = {v:.0f} (10-60 min: <5000-7500 on two occasions suggests refractoriness)")
        elif a.cmd == "cryo":
            pv, mg, n = cryo(a.weight, a.hct, a.current, a.target, a.per_unit)
            print(f"Plasma volume = {pv:.0f} mL; fibrinogen needed = {mg:.0f} mg; about {n} units at {a.per_unit:.0f} mg")
        else:
            o = panel(a.csv)
            print("Excluded:", ", ".join(o["excluded"]) or "none")
            print("Nonreactive heterozygous/unknown-zygosity cell only (not excluded):", ", ".join(o["weak_exclusion"]) or "none")
            print("Not excluded, best single-antibody fit first (Ag+rx+/Ag+rx-/Ag-rx+/Ag-rx-):")
            for ag, w, x, y, z, pv in o["candidates"]:
                print(f"  {ag}: {w}/{x}/{y}/{z}  p={pv:.3f}{'  <- perfect fit' if x == y == 0 and w else ''}")
            print("Check auto control, phase, multiple antibodies and patient phenotype before concluding.")
    except (ValueError, OSError) as e:
        sys.exit(f"Error: {e}")


if __name__ == "__main__":
    main()
