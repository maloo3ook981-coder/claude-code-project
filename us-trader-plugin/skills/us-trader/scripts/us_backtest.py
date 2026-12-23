#!/usr/bin/env python3
"""يختبر الاستراتيجيات والشروط الأربعة على محفظة أمريكية، ويقارنها بدخول عشوائي بالشروط نفسها وبصندوق SPY.

  us_backtest.py --save prices/            يجلب الأسعار مرة ويحفظها، ثم يختبر
  us_backtest.py --csv-dir prices/         من ملفات محفوظة

القواعد مكتوبة قبل رؤية النتائج، وحدود الشروط منقولة من اختبار تاسي دون ضبط، فالسوق الأمريكي عينة خارجية لها.
القائمة هي مكونات اليوم، فالنتائج المطلقة مضخمة بانحياز البقاء. المعنى في الفروق وليس في العائد المطلق.
"""
import argparse
import csv
import datetime as dt
import math
import multiprocessing as mp
import os
import random
import statistics as st
import sys
from array import array
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import trade_tool as tt  # noqa: E402
import us_data as ud  # noqa: E402
import us_trader as ut  # noqa: E402

NAN = float("nan")


def download(job):
    s, out, start = job
    try:
        rows = ud.daily(s, start)
        with open(os.path.join(out, s.replace("^", "") + ".csv"), "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["Date", "Open", "High", "Low", "Close", "Volume"])
            w.writerows([r[0], *(f"{x:.6g}" for x in r[1:5]), f"{r[5]:.0f}"] for r in rows)
    except ud.SourceError as e:
        return f"{s}: {e}"


def prep(job):
    """يحسب لكل يوم ما تحتاجه المحاكاة، بمعلومات ذلك اليوم وما قبله فقط."""
    s, folder, start = job
    try:
        rows = ud.daily(s, start, folder)
    except ud.SourceError:
        return None
    if len(rows) < 300:
        return None
    b = ut.bars(rows)
    t, n = tt.indicators(b), len(rows)
    A = lambda x: array("d", (NAN if v is None else v for v in x))
    val = tt.sma([x * y for x, y in zip(b["c"], b["v"])], 63)
    sig = {k: {} for k in ut.KEYS}
    for i in range(200, n):
        for k, stop in tt.signals(b, t, i).items():
            sig[k][i] = stop
    out = {k: bytes(bool(i >= 200 and fn(b, t, i, 0)) for i in range(n)) for k, fn in (("turtle", tt.x_ll20), ("breakout", tt.x_ll10), ("rsi2", tt.x_rsi2), ("squeeze", tt.x_s20))}
    out["pullback"] = bytes(n)
    return {"s": s, "idx": {d: i for i, d in enumerate(b["d"])}, "o": A(b["o"]), "l": A(b["l"]), "h": A(b["h"]), "c": A(b["c"]), "s100": A(tt.sma(b["c"], 100)),
            "s200": A(t["s200"]), "mom": A([None] * 252 + [b["c"][i - 21] / b["c"][i - 252] - 1 for i in range(252, n)]),
            "vol": A([None if a is None else a / c for a, c in zip(t["atr"], b["c"])]), "val": A(val), "sig": sig, "out": out}


def cross(S, days):
    """لكل يوم: الاتساع وحدّا القوة والهدوء من الأسهم السائلة في ذلك اليوم."""
    res = {}
    for d in days:
        up, mom, vol = [], [], []
        for x in S:
            i = x["idx"].get(d)
            if i is None or not x["val"][i] >= ut.MIN_VALUE or x["s200"][i] != x["s200"][i]:
                continue
            up.append(x["c"][i] > x["s200"][i])
            if x["mom"][i] == x["mom"][i]:
                mom.append(x["mom"][i])
            vol.append(x["vol"][i])
        if len(mom) >= 40:
            res[d] = (sum(up) / len(up), ut.percentile(mom, ut.TOP), ut.percentile(vol, ut.TOP))
    return res


def simulate(S, days, X, spy, rate, keys, on, late, cost, slots=20, seed=None):
    """محفظة بأوزان متساوية. الإشارة عند الإغلاق والتنفيذ عند افتتاح الجلسة التالية.
    on: أرقام الشروط المفعلة (0 السوق، 1 القوة، 2 الهدوء، 3 متوسط 100، s اتجاه SPY). late: الخروج تحت متوسط 100. seed: دخول بلا إشارة، عشوائي إن كان رقماً، وبأقوى زخم أولاً إن كان "mom"."""
    rng = random.Random(seed if seed != "mom" else 0)
    cash, pos, pend, leave, curve, trades, busy = 1.0, {}, [], set(), [], [], 0
    for d in days:
        cash *= 1 + rate.get(d, 0.0) / 252
        eq = cash + sum(p["q"] * p["last"] for p in pos.values())

        def close(j, px):
            nonlocal cash
            p = pos.pop(j)
            cash += p["q"] * px * (1 - cost)
            trades.append((p["d"], px * (1 - cost) / (p["p"] * (1 + cost)) - 1, p["n"], S[j]["s"]))
        for j in list(pos):
            i = S[j]["idx"].get(d)
            if i is not None and j in leave:
                close(j, S[j]["o"][i])
                leave.discard(j)
        for j, stop, k in pend:
            i = S[j]["idx"].get(d)
            if i is None or j in pos or len(pos) >= slots or S[j]["o"][i] <= stop:
                continue
            o, spend = S[j]["o"][i], min(eq / slots, cash)
            if spend < eq / slots * 0.5:
                break
            cash -= spend
            pos[j] = {"q": spend / (o * (1 + cost)), "p": o, "last": o, "stop": stop, "k": k, "d": d, "n": 0,
                      "tgt": o + 2 * (o - stop) if k == "pullback" and not late else None}
        for j in list(pos):
            i, p = S[j]["idx"].get(d), pos[j]
            if i is None:
                continue
            p["n"] += 1
            if S[j]["l"][i] <= p["stop"]:
                close(j, min(S[j]["o"][i], p["stop"]))
            elif p["tgt"] and S[j]["h"][i] >= p["tgt"]:
                close(j, max(S[j]["o"][i], p["tgt"]))
            else:
                p["last"] = c = S[j]["c"][i]
                if (c < S[j]["s100"][i]) if late else (S[j]["out"][p["k"]][i] or p["k"] == "rsi2" and p["n"] >= 10):
                    leave.add(j)
        leave &= set(pos)
        curve.append(cash + sum(p["q"] * p["last"] for p in pos.values()))
        busy += len(pos)
        pend = []
        free = slots - len(pos) + len(leave)
        if free <= 0 or d not in X or (0 in on and X[d][0] <= ut.BREADTH) or ("s" in on and not spy.get(d)):
            continue
        for j, x in enumerate(S):
            i = x["idx"].get(d)
            if i is None or j in pos or not x["val"][i] >= ut.MIN_VALUE:
                continue
            if (1 in on and not x["mom"][i] >= X[d][1]) or (2 in on and not x["vol"][i] <= X[d][2]) or (3 in on and not x["c"][i] > x["s100"][i]):
                continue
            if seed is not None:
                pend.append((j, x["c"][i] * (1 - 2 * x["vol"][i]), "random"))
                continue
            hit = [(x["sig"][k][i], k) for k in keys if i in x["sig"][k]]
            if hit:
                pend.append((j, *max(hit)))
        if seed in (None, "mom"):              # عند التزاحم: الأقوى زخماً أولاً
            pend.sort(key=lambda z: -(lambda v: v if v == v else -9)(S[z[0]]["mom"][S[z[0]]["idx"][d]]))
        else:
            rng.shuffle(pend)
        pend = pend[:free]
    for j in list(pos):
        close(j, pos[j]["last"])
    return curve, trades, busy / (len(days) * slots)


def perf(curve, days, lo, hi):
    c = [v for v, d in zip(curve, days) if lo <= d <= hi]
    y = max((hi - lo).days / 365.25, 1e-9)
    r = [b / a - 1 for a, b in zip(c, c[1:])]
    return (c[-1] / c[0]) ** (1 / y) - 1, tt.maxdd(c), st.mean(r) / st.pstdev(r) * math.sqrt(252) if len(r) > 2 and st.pstdev(r) else 0.0


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--csv-dir")
    p.add_argument("--save")
    p.add_argument("--start", default="2005-01-01", help="بداية البيانات. القياس يبدأ بعد سنة ونصف")
    p.add_argument("--split", default="2016-12-31")
    p.add_argument("--cost", type=float, default=0.20, help="تكلفة الجهة %% شاملة الانزلاق")
    p.add_argument("--slots", type=int, default=20)
    p.add_argument("--random", type=int, default=10, help="عدد تجارب الدخول العشوائي")
    p.add_argument("--quick", action="store_true", help="الأربعة وبدون الهدوء والعشوائي فقط")
    a = p.parse_args()
    start, split, cost = dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.split), a.cost / 100
    names = [s for s, _, _ in ud.universe()]
    folder = a.csv_dir or a.save
    if not folder:
        p.error("حدد --save أو --csv-dir")
    if a.save:
        os.makedirs(a.save, exist_ok=True)
        with ProcessPoolExecutor(8) as ex:
            bad = [x for x in ex.map(download, [(s, a.save, start) for s in [*names, "SPY", "^IRX"]], chunksize=4) if x]
        print(f"تعذر {len(bad)}: {'، '.join(bad[:5])}" if bad else "اكتمل الجلب.", file=sys.stderr)
    with ProcessPoolExecutor() as ex:
        S = [x for x in ex.map(prep, [(s, folder, start) for s in names], chunksize=4) if x]
    sp = ud.daily("SPY", start, folder)
    c = [r[4] for r in sp]
    s200, days = tt.sma(c, 200), [r[0] for r in sp][380:]
    spy = {r[0]: s200[i] is not None and c[i] > s200[i] for i, r in enumerate(sp)}
    rate = {}
    try:
        rate = {r[0]: r[4] / 100 for r in ud.daily("^IRX", start, folder)}
    except ud.SourceError:
        print("تنبيه: لا ملف IRX، فالنقد بعائد صفر.", file=sys.stderr)
    X = cross(S, days)
    lo, hi = days[0], days[-1]
    print(f"# {len(S)} سهماً من مكونات اليوم، {lo} إلى {hi}، تكلفة الجهة {a.cost}%، {a.slots} مركزاً\n"
          f"حالة السوق تحققت في {sum(x[0] > ut.BREADTH for x in X.values()) / len(X):.0%} من الأيام.\n")
    print(f"| الاختبار | عائد سنوي | أقصى هبوط | شارب | حتى {split} | بعده | صفقات | الرابحة | متوسط الصفقة: الأول | الثاني | وسيط الأيام | المشغول |\n" + "|---" * 12 + "|")

    def line(name, curve, tr=None, use=None):
        f, x, y = perf(curve, days, lo, hi), perf(curve, days, lo, split), perf(curve, days, split, hi)
        t = ""
        if tr:
            m = lambda q: f"{st.mean(q):+.2%}" if q else "–"
            t = f"{len(tr)} | {sum(z[1] > 0 for z in tr) / len(tr):.0%} | {m([z[1] for z in tr if z[0] <= split])} | {m([z[1] for z in tr if z[0] > split])} | {st.median(z[2] for z in tr):.0f} | {use:.0%}"
        print(f"| {name} | {f[0]:+.1%} | {f[1]:.0%} | {f[2]:.2f} | {x[0]:+.1%} ({x[1]:.0%}) | {y[0]:+.1%} ({y[1]:.0%}) | {t or ' | | | | '} |", flush=True)
        return f, x, y
    F, G4, NC = ut.KEYS, (0, 1, 2, 3), (0, 1, 3)
    jobs = [(name, k, on, late, None) for key in F for name, k, on, late in (
        (f"{tt.STRATS[key][0]}: الأصل", [key], (), False), (f"{tt.STRATS[key][0]}: مع الأربعة", [key], G4, True))]
    jobs += [(n, F, on, late, None) for n, on, late in (
        ("الخمس: الأصل", (), False), ("الخمس: خروج 100 فقط", (3,), True), ("الخمس: السوق فقط", (0,), False), ("الخمس: القوة فقط", (1,), False),
        ("الخمس: الهدوء فقط", (2,), False), ("**الخمس: الأربعة**", G4, True), ("الخمس: الأربعة، واتجاه SPY بدل الاتساع", ("s", 1, 2, 3), True),
        ("الخمس: الأربعة دون شرط السوق", (1, 2, 3), True), ("الخمس: الأربعة دون شرط الهدوء", NC, True))]
    jobs += [("بلا إشارة، الأقوى زخماً: الأربعة", [], G4, True, "mom"), ("بلا إشارة، الأقوى زخماً: دون الهدوء", [], NC, True, "mom")]
    jobs += [("عشوائي بالأربعة", [], G4, True, k) for k in range(a.random)] + [("عشوائي دون الهدوء", [], NC, True, k) for k in range(a.random)]
    if a.quick:
        jobs = [j for j in jobs if j[4] is not None or j[0].startswith(("**", "الخمس: الأربعة دون شرط الهدوء"))]
    global CTX
    CTX = (S, days, X, spy, rate, cost, a.slots)
    # fork يشارك البيانات بين العمليات دون نسخها
    with ProcessPoolExecutor(mp_context=mp.get_context("fork")) as ex:
        done = list(zip(jobs, ex.map(work, jobs)))
    line("SPY احتفاظ", [r[4] for r in sp][380:])
    ew, v = [], 1.0
    for j, d in enumerate(days):
        if j:
            r = [x["c"][x["idx"][d]] / x["c"][x["idx"][days[j - 1]]] - 1 for x in S if d in x["idx"] and days[j - 1] in x["idx"]]
            v *= 1 + sum(r) / len(r)
        ew.append(v)
    line("كل أسهم القائمة بالتساوي (منحاز)", ew)
    notes = []
    for j, r in done:
        if j[4] in (None, "mom"):
            line(j[0], *r)
    for j, r in done:                           # التركز يكشف نتيجة صنعتها أسهم قليلة نجت
        if j[4] is None and len(j[1]) > 1 and 1 in j[2] and 3 in j[2]:
            by = {}
            for z in r[1]:
                by[z[3]] = by.get(z[3], 0) + z[1]
            top = sorted(by.items(), key=lambda z: -z[1])[:10]
            notes.append(f"{j[0]}: أعلى 10 أسهم صنعت {sum(v for _, v in top) / max(sum(by.values()), 1e-9):.0%} من مجموع عوائد الصفقات ({'، '.join(k for k, _ in top[:5])})")
    for name in ("عشوائي بالأربعة", "عشوائي دون الهدوء"):
        P = sorted(((perf(r[0], days, lo, hi)[0], r) for j, r in done if j[0] == name), key=lambda z: z[0])
        if P:
            line(f"{name} (وسيط {len(P)}، من {P[0][0]:+.1%} إلى {P[-1][0]:+.1%})", *P[len(P) // 2][1])
    print("\n" + "\n".join("- " + x for x in notes))


CTX = None


def work(j):
    S, days, X, spy, rate, cost, slots = CTX
    return simulate(S, days, X, spy, rate, j[1], j[2], j[3], cost, slots, j[4])


if __name__ == "__main__":
    main()
