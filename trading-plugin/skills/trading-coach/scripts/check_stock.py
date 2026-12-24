#!/usr/bin/env python3
"""اختر سهماً، وتُفحص عليه كل الشروط تلقائياً: الاستراتيجيات الست شرطاً شرطاً، ثم اختبارها تاريخياً، ثم الرأي.

python3 check_stock.py البابطين
python3 check_stock.py 2222 AAPL
python3 check_stock.py --all --json data.json     # السوق السعودي كله: من تحققت فيه الشروط الآن؟

للسهم السعودي تُطبق أيضاً الشروط الأربعة: حالة السوق، قوة السهم، هدوؤه، والخروج المتأخر. حسابها يحتاج
أسعار السوق كله، فيستغرق نحو نصف دقيقة. استخدم --no-market لتخطيها.

يجلب الأسعار من Yahoo Finance (query1.finance.yahoo.com). الحساب على آخر إغلاق مكتمل، وليس على سعر اللحظة.
"""
import argparse
import csv
import datetime as dt
import json
import os
import re
import sys
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fetch_prices as fp  # noqa: E402
import trade_tool as tt  # noqa: E402
import zones  # noqa: E402

LIST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets", "tasi_symbols.csv")
ALIAS = {"موبايلي": "7020", "stc": "7010", "الاتصالات السعودية": "7010", "معادن": "1211", "الحبيب": "4013", "اكسترا": "4003"}
MIN_VALUE = 5e6  # حد السيولة نفسه في فلتر تاسي
BREADTH, TOP = 0.50, 200 / 3  # أكثر من نصف السوق فوق متوسط 200، وحدّ الثلث الأقوى والثلث الأكثر تذبذباً
GATES = ("حالة السوق: أكثر من نصف الأسهم فوق متوسط 200", "قوة السهم: من أقوى ثلث في السوق خلال سنة",
         "هدوء السهم: ليس من أكثر ثلث الأسهم تذبذباً", "الاتجاه: الإغلاق فوق متوسط 100، والخروج عند الإغلاق تحته")


def norm(s):
    s = re.sub("[أإآ]", "ا", s.strip().lower()).replace("ة", "ه").replace("ى", "ي").replace("ی", "ي")
    return re.sub(r"\s+", " ", s)


def companies():
    with open(LIST, encoding="utf-8-sig", newline="") as fh:
        return [(r["symbol"], r["name"], r["sector"]) for r in csv.DictReader(fh)]


def resolve(q, cos):
    """يعيد (الرمز، الاسم). الاسم المطابق تماماً يُقدَّم، وإن تعددت النتائج يُطلب التحديد."""
    names = {s: n for s, n, _ in cos}
    if re.fullmatch(r"\d{4}(\.SR)?", q.upper()):
        return q[:4], names.get(q[:4], q[:4])
    x = norm(q)
    alias = {norm(k): v for k, v in ALIAS.items()}
    if x in alias:
        return alias[x], names.get(alias[x], q)
    bare = lambda w: re.sub(r"^(سهم |شركه )?(ال)?", "", w)
    hit = [s for s, n, _ in cos if norm(n) == x] or [s for s, n, _ in cos if bare(norm(n)) == bare(x)] or \
          [s for s, n, _ in cos if bare(x) and bare(x) in norm(n)]
    if len(hit) == 1:
        return hit[0], names[hit[0]]
    if hit:
        sys.exit(f"«{q}» يطابق أكثر من شركة، فاكتب الرمز: " + "، ".join(f"{names[s]} {s}" for s in hit))
    if re.fullmatch(r"[A-Za-z][A-Za-z.\-]{0,9}", q):
        return q.upper(), q.upper()
    sys.exit(f"لم أجد «{q}» في قائمة تاسي. اكتب رمز السهم.")


def conditions(b, t, i):
    """كل شرط على حدة: (الوصف، متحقق أم لا أم None لنقص البيانات، القيمة الفعلية). لا يغيّر قواعد trade_tool."""
    c, f = b["c"][i], lambda x: "غير متاح" if x is None else f"{x:,.2f}"

    def above(label, x, ref):
        same = x is not None and ref is not None and x != ref and f(x) == f(ref)
        g = (lambda y: f"{y:,.4f}") if same else f  # فرق أقل من هللة يظهر بأربع خانات
        return label, None if x is None or ref is None else x > ref, f"{g(x)} مقابل {g(ref)}"

    s50, s200, e20, atr = t["s50"][i], t["s200"][i], t["e20"][i], t["atr"][i]
    up = [above("الإغلاق فوق متوسط 200", c, s200), above("متوسط 50 فوق متوسط 200", s50, s200)]
    rv, r2 = t["rvol"][i], t["rsi2"][i]
    touch = None
    if i >= 3 and t["e20"][i - 3] is not None:
        touch = any(b["l"][j] <= t["e20"][j] for j in (i - 1, i - 2, i - 3))
    tight, pct = None, "غير متاح"
    if i >= 146 and t["width"][i - 126] is not None:
        w = t["width"][i - 126:i]
        low, lim = min(t["width"][i - 5:i]), sorted(w)[len(w) // 10]
        tight, pct = low <= lim, f"أضيق نطاق {low:.1%} مقابل حد {lim:.1%}"
    return {
        "trend200": [above("الإغلاق فوق متوسط 200 بأكثر من 1%", c, s200 and s200 * 1.01)],
        "turtle": [above("الإغلاق فوق أعلى سعر في 55 يوماً", c, t["hh55"][i])],
        "breakout": up + [above("الإغلاق فوق أعلى سعر في 20 يوماً", c, t["hh20"][i]),
                          # بلا كميات منشورة لا يُطبق شرط الحجم، كما في trade_tool
                          ("التداول 1.5 ضعف المعتاد فأكثر", True if rv is None else rv >= 1.5,
                           "بلا كميات، فلم يُطبق" if rv is None else f"{rv:.2f} ضعف")],
        "pullback": up + [("لمس متوسط 20 خلال آخر 3 أيام", touch, f"المتوسط {f(e20)}"),
                          above("الإغلاق فوق أعلى سعر أمس", c, b["h"][i - 1]),
                          above("الإغلاق فوق متوسط 20 الأسي", c, e20)],
        "rsi2": up + [("هبوط سريع: RSI(2) أقل من 10", None if r2 is None else r2 < 10, f"{f(r2)}")],
        "squeeze": [("نطاق السعر ضاق بشدة خلال آخر 5 أيام", tight, pct),
                    above("الإغلاق فوق حد بولنجر العلوي", c, t["up"][i])],
    } if atr else {}


def bars(rows):
    # نفس تقريب ملف CSV، حتى تتطابق النتيجة مع أمر report
    r6 = lambda x: float(f"{x:.6g}")
    q = [[r6(x) for x in r[1:5]] for r in rows]
    return {"d": [r[0] for r in rows], "o": [x[0] for x in q], "h": [max(x) for x in q], "l": [min(x) for x in q],
            "c": [x[3] for x in q], "v": [float(round(r[5])) for r in rows], "ohlc": True}


def traded(b):
    val = [x * y for x, y in zip(b["c"][-63:], b["v"][-63:]) if y > 0]
    return sum(val) / len(val) if val else None


def snap(b, t):
    """ما تحتاجه الشروط الأربعة من سهم واحد. الزخم من قبل سنة إلى قبل شهر، كما في الزخم الشهري."""
    c, i = b["c"], len(b["c"]) - 1
    up = [None if t["s200"][j] is None else c[j] > t["s200"][j] for j in (i, i - 1)]
    return {"d": str(b["d"][i]), "c": c[i], "val": traded(b), "up": up[0], "up1": up[1],
            "mom": c[i - 21] / c[i - 252] - 1 if i >= 252 else None,
            "vol": t["atr"][i] / c[i] if t["atr"][i] else None, "s100": tt.sma(c, 100)[i]}


def extra(b, t):
    """أرقام يومية لملخص السوق. مستويا الاختراق للجلسة القادمة، فيشملان اليوم."""
    c, h, lo, i = b["c"], b["h"], b["l"], len(b["c"]) - 1
    back = lambda n: c[i] / c[i - n] - 1 if i >= n else None
    return {"w": back(5), "m3": back(63), "turn": c[i] * b["v"][i], "rv": t["rvol"][i], "hh20": max(h[-20:]), "hh55": max(h[-55:]),
            "new_hi": i >= 250 and h[i] >= max(h[-250:]), "new_lo": i >= 250 and lo[i] <= min(lo[-250:])}


def light(sym):
    try:
        b = bars(fp.prices(sym, dt.date.today() - dt.timedelta(days=900))[0])
    except Exception:  # سهم واحد متعذر لا يوقف حساب السوق، والحد الأدنى للعدد في market
        return None
    return snap(b, tt.indicators(b)) if len(b["c"]) >= 60 and any(b["v"][-5:]) else None


def percentile(xs, p):
    xs = sorted(xs)
    k = (len(xs) - 1) * p / 100
    j = int(k)
    return xs[j] + (k - j) * (xs[min(j + 1, len(xs) - 1)] - xs[j])


def market(snaps, total):
    """حالة السوق وحدود المقارنة من الأسهم السائلة على آخر إغلاق. None إن وصلت بيانات أقل من 80% من الشركات."""
    got = [q for q in snaps if q]
    if len(got) < 0.8 * total:
        return None
    last = max(q["d"] for q in got)
    x = [q for q in got if q["d"] == last and (q["val"] or 0) >= MIN_VALUE]
    if len(x) < 40:
        return None
    share = lambda k: (lambda z: sum(z) / len(z))([q[k] for q in x if q[k] is not None])
    return {"d": last, "n": len(x), "up": share("up"), "up1": share("up1"),
            "mom": percentile([q["mom"] for q in x if q["mom"] is not None], TOP),
            "vol": percentile([q["vol"] for q in x if q["vol"]], TOP)}


def gates(q, m):
    """الشروط الأربعة: (متحقق أم لا أم None، القيمة). اختُبرت مجتمعة على تاسي، انظر references/evidence-and-markets.md."""
    f = lambda x: f"{x:,.2f}"
    mom, vol, s100 = q["mom"], q["vol"], q["s100"]
    return [(m["up"] > BREADTH, f"{m['up']:.0%} من الأسهم السائلة، والمطلوب أكثر من {BREADTH:.0%}"),
            (None, "يحتاج تاريخ سنة") if mom is None else (mom >= m["mom"], f"{mom:+.0%} دون آخر شهر، والحد {m['mom']:+.0%}"),
            (None, "غير متاح") if vol is None else (vol <= m["vol"], f"{vol:.1%} يومياً، والحد {m['vol']:.1%}"),
            (None, "يحتاج 100 يوم") if s100 is None else (q["c"] > s100, f"{f(q['c'])} مقابل {f(s100)}")]


def apply_gates(r, m):
    """يضيف الشروط الأربعة للنتيجة، ولا يترك رأياً يشجع على الدخول إن لم تكتمل."""
    if "err" in r or not m or r["d"] != m["d"]:
        return r
    g = r["gate"] = gates(r["q"], m)
    if r["sig"]:
        miss = [GATES[j].split(":")[0] for j, (o, _) in enumerate(g) if not o]
        if (r["val"] or 0) < MIN_VALUE:
            miss.append("السيولة")
        names = "، ".join(tt.STRATS[k][0] for k in r["sig"])
        if miss:
            r["op"], r["why"] = "انتظار", f"توجد إشارة ({names})، لكن لم يتحقق: {'، '.join(miss)}."
        elif r["op"] != "مرشح لصفقة":
            r["op"], r["why"] = "صفقة ورقية", (f"تحققت إشارة ({names}) مع الشروط الأربعة. "
                                              "الدليل من اختبار السوق كله، ولم يثبت على هذا السهم وحده.")
    return r


def check(sym, name, sector="", fee=0.18, slip=0.05, start=dt.date(2014, 1, 1)):
    try:
        rows, note = fp.prices(sym, start)
    except Exception as x:  # الشبكة أو تغير في المصدر: يُذكر السهم ولا يتوقف الفحص
        return {"s": sym, "n": name, "g": sector, "err": f"تعذر الجلب ({x})"}
    if len(rows) < 60:
        return {"s": sym, "n": name, "g": sector, "err": f"تاريخ السهم {len(rows)} يوماً فقط، وأحتاج 60 على الأقل"}
    b = bars(rows)
    if not any(b["v"][-5:]):  # السعر المجمد يعطي وقفاً يساوي السعر وإشارات وهمية
        return {"s": sym, "n": name, "g": sector, "d": str(b["d"][-1]), "c": b["c"][-1],
                "err": f"بلا كميات تداول في آخر 5 جلسات (آخر سعر {b['c'][-1]:,.2f}). قد يكون السهم موقوفاً، فلم يُفحص"}
    t = tt.indicators(b)
    i = len(b["c"]) - 1
    c, atr = b["c"][i], t["atr"][i]
    lv = tt.levels(b, atr)
    out = {"s": sym, "n": name, "g": sector, "d": str(b["d"][i]), "c": c, "p": c / b["c"][i - 1] - 1,
           "atr": atr, "s50": t["s50"][i], "s200": t["s200"][i], "rsi": t["rsi14"][i], "adx": t["adx"][i],
           "val": traded(b), "q": snap(b, t), "x": extra(b, t), "hi": max(b["h"][-250:]), "lo": min(b["l"][-250:]),
           "res": min((p for p, _ in lv if p > c), default=None), "sup": max((p for p, _ in lv if p <= c), default=None),
           "days": len(rows), "note": note.strip("، "), "cond": conditions(b, t, i),
           "px": b["c"][-250:], "a200": t["s200"][-250:]}
    if len(rows) >= 450:
        res = tt.backtest(b, (fee + slip) / 100, list(tt.STRATS))
        op, why, v, sig = tt.opinion(b, t, res)
        out.update(op=op, why=why, sig=sig, span=[str(x) for x in res["all"]["span"]], hold=res["all"]["hold"],
                   bt={k: [r["n"], r["win"], r["avg"], r["cagr"], r["dd"], v[k][1]] for k, r in
                       ((k, res["all"][k]) for k in tt.STRATS)})
    else:
        out.update(op="لا يكفي التاريخ للحكم", why=f"للسهم {len(rows)} يوم تداول، والاختبار يحتاج 450.",
                   sig=tt.signals(b, t, i), bt=None, hold=None, span=None)
    return out


def show(r):
    if "err" in r:
        print(f"# {r['n']} {r['s']}\n{r['err']}\n")
        return
    f = lambda x: "غير متاح" if x is None else f"{x:,.2f}"
    print(f"# {r['n']} {r['s']}: {r['op']}\n{r['why']}\nإغلاق {r['d']}: {f(r['c'])} ({r['p']:+.2%})\n")
    if "gate" in r:
        print(f"**الشروط الأربعة: تحقق {sum(o is True for o, _ in r['gate'])} من 4**")
        for label, (o, val) in zip(GATES, r["gate"]):
            print(f"- {'✅' if o else '❌' if o is False else '❔'} {label} ({val})")
        print()
    print("| الاستراتيجية | الشروط | صفقات | الرابحة | عائد سنوي | أقصى هبوط | حكم الاختبار |\n|---|---|---|---|---|---|---|")
    for k, cs in r["cond"].items():
        x = r["bt"] and r["bt"][k]
        tail = f"{x[0]} | {x[1]:.0%} | {x[3]:+.1%} | {x[4]:.0%} | {x[5]}" if x else "– | – | – | – | تاريخ قصير"
        print(f"| {tt.STRATS[k][0]} | {sum(o is True for _, o, _ in cs)} من {len(cs)} | {tail} |")
    if r["hold"]:
        print(f"| شراء واحتفاظ | | | | {r['hold'][0]:+.1%} | {r['hold'][1]:.0%} | للمقارنة |")
    for k, cs in r["cond"].items():
        print(f"\n**{tt.STRATS[k][0]}**")
        for label, o, val in cs:
            print(f"- {'✅' if o else '❌' if o is False else '❔'} {label} ({val})")
        if k in r["sig"]:
            s, risk = r["sig"][k], r["c"] - r["sig"][k]
            print(f"- إشارة: مرجع الدخول {f(r['c'])}، الوقف {f(s)} (مخاطرة {risk / r['c']:.1%})"
                  + (f"، والخروج عند إغلاق تحت متوسط 100 (الآن {f(r['q']['s100'])})" if "gate" in r else
                     f"، الهدف {f(r['c'] + 2 * risk)}" if k == "pullback" else ""))
        elif k == "trend200" and cs[0][1]:
            print("- حالة مستمرة وليست إشارة دخول جديدة")
    liq = "غير متاحة" if r["val"] is None else f"{r['val'] / 1e6:,.1f} مليون يومياً" + (
        "" if r["val"] >= MIN_VALUE else "، أقل من 5 ملايين ⚠️")
    print(f"\nالسيولة (3 أشهر): {liq}. RSI {f(r['rsi'])}، ADX {f(r['adx'])}، الدعم {f(r['sup'])}، المقاومة {f(r['res'])}.")
    if r["span"]:
        print(f"الاختبار من {r['span'][0]} إلى {r['span'][1]} بعد التكاليف، بقواعد الخروج الأصلية"
              + (" ودون الشروط الأربعة." if "gate" in r else "."))
    if r["note"]:
        print(f"تنبيه البيانات: {r['note']}")
    print("لم تُفحص الشرعية ولا الأخبار ولا القوائم المالية.\n")


def zone(r, legal):
    """منطقة المضاربة: من الإشارة القائمة، وإلا من أقرب اختراق. None إن لم تكتمل الشرعية أو لم تُفحص."""
    if not legal or "err" in r or not r.get("atr"):
        return None
    miss = [GATES[j].split(":")[0] for j, (o, _) in enumerate(r.get("gate", [])) if not o] + ([] if (r["val"] or 0) >= MIN_VALUE else ["السيولة"])
    if "gate" not in r:
        miss.append("الشروط الأربعة، ولم تُحسب")
    note = f"ينقصها: {'، '.join(miss)}" if miss else ""
    if r["sig"] and not miss:                   # إشارة ينقصها شرط لا تفتح دخولاً، فتُعرض خطة الاختراق كما في جدول الانتظار
        return zones.trade(r["c"], r["c"], max(r["sig"].values()), r["q"]["s100"], True)
    _, lv, stop = zones.trigger(r)
    return zones.trade(r["c"], lv, stop, r["q"]["s100"], False, note or "الشروط الأربعة متحققة، وتنتظر الإشارة")


def compact(r):
    g = lambda x: None if x is None else float(f"{x:.4g}")
    walk = lambda x: g(x) if isinstance(x, float) else [walk(y) for y in x] if isinstance(x, (list, tuple)) else \
        {k: walk(y) for k, y in x.items()} if isinstance(x, dict) else x
    keep = {k: r[k] for k in ("c", "px") if k in r}
    out = walk({k: v for k, v in r.items() if k not in keep and k not in ("q", "x")})
    if "q" in r:
        out["s100"] = g(r["q"]["s100"])
    if "cond" in out:  # أوصاف الشروط ثابتة، فتُكتب في الصفحة مرة واحدة
        out["cond"] = {k: [[o, v] for _, o, v in cs] for k, cs in out["cond"].items()}
    if "c" in keep:
        out["c"] = round(keep["c"], 3)
    if "px" in keep:
        out["px"] = [round(x, 2) for x in keep["px"]]
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("stocks", nargs="*", help="اسم الشركة أو رمزها")
    p.add_argument("--all", action="store_true", help="كل شركات تاسي في القائمة")
    p.add_argument("--json", help="حفظ النتائج، سطر لكل شركة")
    p.add_argument("--no-market", action="store_true", help="بلا الشروط الأربعة، وأسرع لسهم واحد")
    p.add_argument("--fee", type=float, default=0.18, help="عمولة الجهة الواحدة %% شاملة الضريبة")
    p.add_argument("--slippage", type=float, default=0.05)
    a = p.parse_args()
    cos = companies()
    sector = {s: g for s, _, g in cos}
    todo = cos if a.all else [(*(z := resolve(q, cos)), sector.get(z[0], "")) for q in a.stocks]
    if not todo:
        p.error("اكتب اسم سهم أو استخدم --all")
    with ProcessPoolExecutor(min(8, len(todo))) as ex:
        res = list(ex.map(check, *zip(*todo), [a.fee] * len(todo), [a.slippage] * len(todo)))
    m, tasi = None, {s for s, *_ in cos}
    if not a.no_market and any(r["s"] in tasi and "err" not in r for r in res):
        if a.all:
            m = market([r.get("q") for r in res], len(cos))
        else:
            with ProcessPoolExecutor(8) as ex:
                m = market(list(ex.map(light, [s for s, *_ in cos], chunksize=4)), len(cos))
        if m:
            res = [apply_gates(r, m) if r["s"] in tasi else r for r in res]
            print(f"حالة السوق على إغلاق {m['d']}: {m['up']:.0%} من {m['n']} سهماً سائلاً فوق متوسط 200 (الجلسة السابقة "
                  f"{m['up1']:.0%}). {'مناسبة' if m['up'] > BREADTH else 'غير مناسبة'} للدخول، والمطلوب أكثر من {BREADTH:.0%}.\n")
        else:
            print("تعذر حساب حالة السوق، فلم تُطبق الشروط الأربعة.\n")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            fh.write("[\n" + ",\n".join(json.dumps(compact(r), ensure_ascii=False, separators=(",", ":")) for r in res) + "\n]\n")
    if not a.all:
        for r in res:
            show(r)
        return
    good = [r for r in res if "err" not in r]
    print("\n".join(f"{r['n']} {r['s']}: {r['err']}" for r in res if "err" in r), file=sys.stderr)
    last = max((r["d"] for r in good), default=None)
    print(f"فُحصت {len(good)} من {len(res)} شركة، على إغلاق {last}.")
    now = [r for r in good if r["d"] == last]
    if m:
        liquid = [r for r in now if "gate" in r and (r["val"] or 0) >= MIN_VALUE]
        strong = [r for r in liquid if all(o for o, _ in r["gate"][1:])]
        ready = [r for r in strong if r["gate"][0][0] and r["sig"]]
        print(f"\nإشارة مع الشروط الأربعة: {len(ready)}")
        for r in ready:
            print(f"- {r['n']} {r['s']}: {r['c']:,.2f}، {'، '.join(tt.STRATS[k][0] for k in r['sig'])}، "
                  f"الوقف {max(r['sig'].values()):,.2f}، الخروج تحت {r['q']['s100']:,.2f}")
        print(f"\nقوية وهادئة وفوق متوسط 100، بصرف النظر عن حالة السوق: {len(strong)}")
        print("، ".join(f"{r['n']} {r['s']}" for r in sorted(strong, key=lambda r: -r["q"]["mom"])))
    for k in tt.STRATS:
        if k != "trend200":
            hit = [r for r in now if k in r["sig"]]
            print(f"\n{tt.STRATS[k][0]}: {len(hit)}")
            for r in hit:
                print(f"- {r['n']} {r['s']}: {r['c']:,.2f}، الوقف {r['sig'][k]:,.2f}، {r['op']}"
                      + ("" if (r["val"] or 0) >= MIN_VALUE else "، سيولة ضعيفة"))


if __name__ == "__main__":
    main()
