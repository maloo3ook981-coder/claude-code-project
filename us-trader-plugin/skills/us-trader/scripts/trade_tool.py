#!/usr/bin/env python3
"""أداة المضارب: حجم الصفقة، التوقع الرياضي، قراءة الشارت، اختبار الاستراتيجيات، ودفتر الصفقات.

تعمل بـ Python 3 وحده دون مكتبات. ملف الأسعار CSV بأعمدة:
Date, Open, High, Low, Close, Volume (تقبل Close وحده، وعندها تقل دقة ATR والوقف).
الشراء فقط (Long only) ودون رافعة.
"""
import argparse
import csv
import datetime as dt
import html
import json
import math
import os
import random
import statistics as st
import sys

# عمولة 0.155% للجهة + ضريبة القيمة المضافة 15% عليها، تقريباً. غيّرها حسب وسيطك.
FEE = 0.18
SLIP = 0.05


# ---------- قراءة البيانات ----------
def num(x):
    x = (x or "").strip().replace(",", "").replace("%", "")
    mult = {"K": 1e3, "M": 1e6, "B": 1e9}.get(x[-1:].upper(), 1)  # بعض المواقع تكتب الحجم 2.06M
    try:
        v = float(x[:-1] if mult > 1 else x) * mult
        return v if math.isfinite(v) else None
    except ValueError:
        return None


def date_format(raw):
    """صيغة واحدة للملف كله؛ فقراءة كل صف منفرداً تخلط اليوم بالشهر."""
    def good(f):
        k = 0
        for x in raw:
            try:
                dt.datetime.strptime(x, f)
                k += 1
            except ValueError:
                pass
        return k
    fmts = ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%m-%d-%Y")
    score = {f: good(f) for f in fmts}
    best = max(fmts, key=score.get)
    if not score[best]:
        sys.exit("لم أستطع قراءة التاريخ. استخدم صيغة 2026-02-01.")
    if [score[f] for f in fmts].count(score[best]) > 1:
        print("تنبيه: لا يتضح أي الرقمين اليوم وأيهما الشهر، وقد قُرئ يوم/شهر. الأسلم صيغة 2026-02-01.", file=sys.stderr)
    return best


ALIASES = {
    "date": ("date", "التاريخ", "time", "datetime"),
    "o": ("open", "الافتتاح", "price open"),
    "h": ("high", "الأعلى", "أعلى"),
    "l": ("low", "الأدنى", "أدنى"),
    "c": ("close", "الإغلاق", "إغلاق", "price", "last"),
    "v": ("volume", "الكمية", "الحجم", "vol", "vol."),
}


def jump_note(name, ds, c):
    """قفزة يومية كبيرة غالباً تقسيم أو منحة غير معدلة، وهي تفسد كل الحسابات."""
    j = [str(ds[i]) for i in range(1, len(c)) if c[i] and c[i - 1] and abs(c[i] / c[i - 1] - 1) > 0.3]
    if j:
        print(f"تنبيه: {name} فيه {len(j)} تغير يومي فوق 30% ({'، '.join(j[-3:])}). "
              "تحقق أن الأسعار معدلة للمنح والتقسيم.", file=sys.stderr)


def load(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        sys.exit("الملف فارغ.")
    names = {(k or "").strip().lower(): k for k in rows[0]}
    col = {k: next((names[a] for a in al if a in names), None) for k, al in ALIASES.items()}
    if not col["date"] or not col["c"]:
        sys.exit(f"أحتاج عمودي Date وClose على الأقل. الموجود: {list(rows[0])}")
    raw = [(r[col["date"]] or "").strip().split("T")[0].split(" ")[0] for r in rows]
    fmt = date_format(raw)
    bars, skipped = {}, 0
    for r, x in zip(rows, raw):
        c = num(r[col["c"]])
        try:
            d = dt.datetime.strptime(x, fmt).date()
        except ValueError:
            d = None
        if d is None or c is None or c <= 0:
            skipped += 1
            continue
        g = lambda k: num(r[col[k]]) if col[k] else None
        o, h, l, v = g("o") or c, g("h") or c, g("l") or c, g("v")
        bars[d] = (o, max(o, h, l, c), min(o, h, l, c), c, v or 0.0)
    if skipped:
        print(f"تنبيه: تجاهلت {skipped} صفاً غير مقروء.", file=sys.stderr)
    ds = sorted(bars)
    if len(ds) < 60:
        sys.exit(f"البيانات {len(ds)} يوماً فقط. أحتاج 60 على الأقل، و200 لمتوسط 200.")
    b = list(zip(*(bars[d] for d in ds)))
    jump_note(path, ds, b[3])
    return {"d": ds, "o": list(b[0]), "h": list(b[1]), "l": list(b[2]), "c": list(b[3]), "v": list(b[4]),
            "ohlc": bool(col["h"] and col["l"])}


# ---------- المؤشرات ----------
def sma(x, n):
    out, s = [None] * len(x), 0.0
    for i, a in enumerate(x):
        s += a
        if i >= n:
            s -= x[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def avg_traded(x, n):
    """متوسط آخر n جلسة لها تداول. الصفر في المصادر المجانية غالباً عطلة أو رقم ناقص، وليس غياب تداول."""
    out, q = [], []
    for a in x:
        if a > 0:
            q.append(a)
            if len(q) > n:
                q.pop(0)
        out.append(sum(q) / n if len(q) == n else None)
    return out


def ema(x, n):
    out, k = [None] * len(x), 2 / (n + 1)
    if len(x) < n:
        return out
    e = sum(x[:n]) / n
    out[n - 1] = e
    for i in range(n, len(x)):
        e += k * (x[i] - e)
        out[i] = e
    return out


def wilder(x, n, start=0):
    """متوسط وايلدر؛ يبدأ من أول قيمة صالحة عند start."""
    out = [None] * len(x)
    if len(x) < start + n:
        return out
    e = sum(x[start:start + n]) / n
    out[start + n - 1] = e
    for i in range(start + n, len(x)):
        e += (x[i] - e) / n
        out[i] = e
    return out


def rsi(c, n=14):
    up = [0.0] + [max(c[i] - c[i - 1], 0) for i in range(1, len(c))]
    dn = [0.0] + [max(c[i - 1] - c[i], 0) for i in range(1, len(c))]
    u, d = wilder(up, n, 1), wilder(dn, n, 1)
    out = []
    for a, b in zip(u, d):
        if a is None:
            out.append(None)
        elif a + b == 0:
            out.append(50.0)
        else:
            out.append(100 * a / (a + b))
    return out


def atr_adx(b, n=14):
    h, l, c = b["h"], b["l"], b["c"]
    tr, pdm, mdm = [h[0] - l[0]], [0.0], [0.0]
    for i in range(1, len(c)):
        tr.append(max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])))
        u, d = h[i] - h[i - 1], l[i - 1] - l[i]
        pdm.append(u if u > d and u > 0 else 0.0)
        mdm.append(d if d > u and d > 0 else 0.0)
    a, p, m = wilder(tr, n, 1), wilder(pdm, n, 1), wilder(mdm, n, 1)
    dx = []
    for x, y in zip(p, m):
        dx.append(0.0 if x is None or x + y == 0 else 100 * abs(x - y) / (x + y))
    return a, wilder(dx, n, n)


def rolling(x, n, fn):
    """أعلى/أدنى آخر n يوم قبل اليوم الحالي (لا يشمله، منعاً للنظر للمستقبل)."""
    return [fn(x[i - n:i]) if i >= n else None for i in range(len(x))]


def indicators(b):
    c = b["c"]
    a, adx = atr_adx(b)
    mid = sma(c, 20)
    sd = [st.pstdev(c[i - 19:i + 1]) if i >= 19 else None for i in range(len(c))]
    width = [None if m is None else 4 * s / m for m, s in zip(mid, sd)]
    e12, e26 = ema(c, 12), ema(c, 26)
    macd = [None if y is None else x - y for x, y in zip(e12, e26)]
    sig = [None] * 25 + ema(macd[25:], 9)
    va = [None] + avg_traded(b["v"], 20)[:-1]
    return {
        "s5": sma(c, 5), "s20": mid, "s50": sma(c, 50), "s200": sma(c, 200), "e20": ema(c, 20),
        "rsi14": rsi(c, 14), "rsi2": rsi(c, 2), "atr": a, "adx": adx,
        "up": [None if m is None else m + 2 * s for m, s in zip(mid, sd)], "width": width,
        "hh20": rolling(b["h"], 20, max), "ll10": rolling(b["l"], 10, min),
        "hh55": rolling(b["h"], 55, max), "ll20": rolling(b["l"], 20, min),
        "macd": macd, "sig": sig,
        "rvol": [v / x if x else None for v, x in zip(b["v"], va)],
    }


# ---------- الاستراتيجيات ----------
# entry(b, t, i) تعيد وقفاً مبدئياً إن تحقق الشرط عند إغلاق اليوم i، وإلا None. التنفيذ عند افتتاح i+1.
# exit_(b, t, i, held) تعيد True للخروج عند افتتاح i+1. trail تعيد وقفاً متحركاً أو None.
def ok(*v):
    return all(x is not None for x in v)


def uptrend(b, t, i):
    return ok(t["s200"][i], t["s50"][i]) and b["c"][i] > t["s200"][i] and t["s50"][i] > t["s200"][i]


def e_rsi2(b, t, i):
    if uptrend(b, t, i) and ok(t["rsi2"][i]) and t["rsi2"][i] < 10:
        return b["c"][i] - 3 * t["atr"][i]


def x_rsi2(b, t, i, held):
    return b["c"][i] > t["s5"][i] or held >= 10


def e_pull(b, t, i):
    """ارتداد من متوسط 20: لمس المتوسط خلال 3 أيام ثم إغلاق فوق أعلى أمس."""
    if i < 3 or not uptrend(b, t, i) or not ok(t["e20"][i - 3]):
        return None
    touched = any(b["l"][j] <= t["e20"][j] for j in (i - 1, i - 2, i - 3))
    if touched and b["c"][i] > b["h"][i - 1] and b["c"][i] > t["e20"][i]:
        return min(b["l"][i - 3:i + 1]) - 0.25 * t["atr"][i]


def e_break20(b, t, i):
    if uptrend(b, t, i) and ok(t["hh20"][i]) and b["c"][i] > t["hh20"][i]:
        rv = t["rvol"][i]
        if rv is None or rv >= 1.5:
            return b["c"][i] - 2 * t["atr"][i]


def x_ll10(b, t, i, held):
    return b["c"][i] < t["ll10"][i]


def e_turtle(b, t, i):
    if ok(t["hh55"][i], t["atr"][i]) and b["c"][i] > t["hh55"][i]:
        return b["c"][i] - 2 * t["atr"][i]


def x_ll20(b, t, i, held):
    return b["c"][i] < t["ll20"][i]


def e_squeeze(b, t, i):
    if i < 146 or not ok(t["width"][i - 126]) or b["c"][i] <= t["up"][i]:
        return None
    w = t["width"][i - 126:i]
    if min(t["width"][i - 5:i]) <= sorted(w)[len(w) // 10]:
        return b["c"][i] - 2 * t["atr"][i]


def x_s20(b, t, i, held):
    return b["c"][i] < t["s20"][i]


def e_trend(b, t, i):
    if i and ok(t["s200"][i], t["atr"][i]) and b["c"][i] > t["s200"][i] * 1.01:
        return 0.0


def x_trend(b, t, i, held):
    return b["c"][i] < t["s200"][i] * 0.99


def x_never(b, t, i, held):
    return False


STRATS = {
    "trend200": ("متابعة الاتجاه (متوسط 200)", e_trend, x_trend, None),
    "turtle": ("اختراق 55 يوماً (السلاحف)", e_turtle, x_ll20, None),
    "breakout": ("اختراق 20 يوماً بحجم مرتفع", e_break20, x_ll10, None),
    "pullback": ("ارتداد من متوسط 20، هدف 2R", e_pull, x_never, 2.0),
    "rsi2": ("شراء التراجع RSI(2)", e_rsi2, x_rsi2, None),
    "squeeze": ("انفجار بعد انضغاط بولنجر", e_squeeze, x_s20, None),
}


def run(b, t, key, cost, lo=0, hi=None, rules=None):
    """يعيد (الصفقات، منحنى رأس المال، نسبة الأيام داخل السوق). cost كسر عشري للجهة الواحدة. rules بديل عن STRATS."""
    _, entry, exit_, target = (rules or STRATS)[key]
    hi = hi or len(b["c"])
    eq, curve, trades = 1.0, [1.0], []
    pos = None
    pend_in = pend_out = None
    inside = 0
    for i in range(lo, hi):
        o, h, l, c = b["o"][i], b["h"][i], b["l"][i], b["c"][i]
        px = None
        if pos and pend_out:
            px = o
        if not pos and pend_in is not None:
            if o > pend_in:  # إن افتتح تحت الوقف تُلغى الصفقة
                pos = {"p": o, "stop": pend_in, "i": i, "eq": eq,
                       "tgt": o + target * (o - pend_in) if target else None}
        pend_in = pend_out = None
        if pos:
            inside += 1
            # عند اجتماع الوقف والهدف في يوم واحد نفترض الوقف أولاً
            if px is None and l <= pos["stop"]:
                px = min(o, pos["stop"])
            if px is None and pos["tgt"] and h >= pos["tgt"]:
                px = max(o, pos["tgt"])
            if px is None and i == hi - 1:
                px = c
            if px is not None:
                r = px * (1 - cost) / (pos["p"] * (1 + cost)) - 1
                risk = (pos["p"] - pos["stop"]) / pos["p"]
                eq = pos["eq"] * (1 + r)
                trades.append({"in": b["d"][pos["i"]], "out": b["d"][i], "r": r,
                               "R": r / risk if pos["stop"] > 0 else None, "days": i - pos["i"]})
                pos = None
            else:
                eq = pos["eq"] * c * (1 - cost) / (pos["p"] * (1 + cost))
        curve.append(eq)
        if i < hi - 1:
            if pos:
                pend_out = exit_(b, t, i, i - pos["i"] + 1)
            else:
                pend_in = entry(b, t, i)
    return trades, curve, inside / max(hi - lo, 1)


def maxdd(curve):
    top, dd = curve[0], 0.0
    for x in curve:
        top = max(top, x)
        dd = min(dd, x / top - 1)
    return dd


def stats(trades, curve, years, inside):
    r = [x["r"] for x in trades]
    w, ls = [x for x in r if x > 0], [x for x in r if x <= 0]
    n = len(r)
    m = st.mean(r) if r else 0.0
    sd = st.stdev(r) if n > 1 else 0.0
    return {"n": n, "win": len(w) / n if n else 0.0, "avg": m,
            "pf": sum(w) / -sum(ls) if ls and sum(ls) else (math.inf if w else 0.0),
            "cagr": curve[-1] ** (1 / years) - 1 if curve[-1] > 0 else -1.0,
            "dd": maxdd(curve), "t": m / (sd / math.sqrt(n)) if sd else 0.0, "in": inside}


def hold(b, lo, hi, cost, years):
    e = b["c"][lo] * (1 + cost)
    curve = [1.0] + [x * (1 - cost) / e for x in b["c"][lo:hi]]
    return curve[-1] ** (1 / years) - 1, maxdd(curve)


def years_of(b, lo, hi):
    return max((b["d"][hi - 1] - b["d"][lo]).days / 365.25, 1e-9)


def backtest(b, cost, keys, split=0.5, rules=None):
    """يبدأ القياس بعد 200 يوم ليكون لكل الاستراتيجيات والاحتفاظ نفس نقطة البداية."""
    t = {**indicators(b), "s100": sma(b["c"], 100)}
    n = len(b["c"])
    start = 200
    if n - start < 250:
        sys.exit(f"للاختبار أحتاج 450 يوماً على الأقل (نحو سنتين)، والموجود {n}.")
    cut = start + int((n - start) * split)
    out = {}
    for name, lo, hi in (("all", start, n), ("a", start, cut), ("b", cut, n)):
        y = years_of(b, lo, hi)
        out[name] = {k: stats(*(lambda z: (z[0], z[1], y, z[2]))(run(b, t, k, cost, lo, hi, rules))) for k in keys}
        out[name]["hold"] = hold(b, lo, hi, cost, y)
        out[name]["span"] = (b["d"][lo], b["d"][hi - 1])
    return out


# ---------- الأوامر ----------
def cmd_backtest(a):
    b = load(a.csv)
    keys = list(STRATS) if a.strategy == "all" else [a.strategy]
    cost = (a.fee + a.slippage) / 100
    res = backtest(b, cost, keys)
    print(f"# اختبار تاريخي: {a.csv}")
    print(f"التكلفة: {cost * 100:.2f}% لكل جهة (عمولة {a.fee}% + انزلاق {a.slippage}%)، أي {cost * 200:.2f}% للصفقة كاملة.")
    if not b["ohlc"]:
        print("تنبيه: الملف بلا أعلى وأدنى، فالوقف يُفحص عند الإغلاق فقط والنتيجة أقل دقة.")
    if not any(b["v"]):
        print("تنبيه: لا يوجد حجم تداول، فشرط الحجم في استراتيجية breakout غير مفعّل.")
    for name, title in (("all", "الفترة كاملة"), ("a", "النصف الأول"), ("b", "النصف الثاني")):
        r = res[name]
        print(f"\n## {title}: {r['span'][0]} إلى {r['span'][1]}")
        print("| الاستراتيجية | صفقات | نسبة الربح | متوسط الصفقة | معامل الربح | عائد سنوي | أقصى هبوط | داخل السوق | t |")
        print("|---|---|---|---|---|---|---|---|---|")
        for k in keys:
            s = r[k]
            print(f"| {STRATS[k][0]} | {s['n']} | {s['win']:.0%} | {s['avg']:+.2%} | {s['pf']:.2f} | "
                  f"{s['cagr']:+.1%} | {s['dd']:.0%} | {s['in']:.0%} | {s['t']:.1f} |")
        h = r["hold"]
        print(f"| **شراء واحتفاظ** | 1 | | | | {h[0]:+.1%} | {h[1]:.0%} | 100% | |")
    print("\nكيف تقرأها: أقل من 30 صفقة لا يكفي للحكم. t أقل من 2 يعني أن النتيجة قد تكون حظاً. "
          "الاستراتيجية التي تنجح في نصف وتفشل في الآخر غير موثوقة. الأسعار غير المعدلة للتوزيعات والمنح تفسد النتيجة.")


def levels(b, a, look=250, w=5):
    """قمم وقيعان محورية مدمجة إذا تقاربت بأقل من ATR واحد."""
    n = len(b["c"])
    pts = []
    for i in range(max(w, n - look), n - w):
        if b["h"][i] == max(b["h"][i - w:i + w + 1]):
            pts.append(b["h"][i])
        if b["l"][i] == min(b["l"][i - w:i + w + 1]):
            pts.append(b["l"][i])
    pts.sort()
    groups = []
    for p in pts:
        if groups and p - groups[-1][0] <= a:
            groups[-1].append(p)
        else:
            groups.append([p])
    return [(st.mean(g), len(g)) for g in groups]


def cmd_analyze(a):
    b = load(a.csv)
    t = indicators(b)
    i = len(b["c"]) - 1
    c, atr = b["c"][i], t["atr"][i]
    f = lambda x, d=2: "غير متاح" if x is None else f"{x:,.{d}f}"
    age = (dt.date.today() - b["d"][i]).days
    print(f"# قراءة فنية: {a.csv}\nآخر إغلاق {f(c)} بتاريخ {b['d'][i]}")
    if age > 5:
        print(f"⚠️ البيانات عمرها {age} يوماً. لا تبنِ عليها صفقة اليوم.")
    if not b["ohlc"]:
        print("⚠️ الملف بلا أعلى وأدنى: ATR والدعوم تقريبية.")
    s50, s200 = t["s50"][i], t["s200"][i]
    if s200 is None:
        trend = "غير محدد (أقل من 200 يوم)"
    elif c > s200 and s50 > s200:
        trend = "صاعد"
    elif c < s200 and s50 < s200:
        trend = "هابط"
    else:
        trend = "انتقالي أو عرضي"
    val = st.mean([x * y for x, y in zip(b["c"][-20:], b["v"][-20:])])
    print("\n| البند | القيمة |\n|---|---|")
    for k, v in (("الاتجاه", trend), ("متوسط 20 / 50 / 200", f"{f(t['s20'][i])} / {f(s50)} / {f(s200)}"),
                 ("RSI 14", f(t["rsi14"][i], 0)),
                 ("ADX (قوة الاتجاه، فوق 25 قوي)", f(t["adx"][i], 0)),
                 ("MACD / الإشارة", f"{f(t['macd'][i], 3)} / {f(t['sig'][i], 3)}"),
                 ("ATR 14 (التذبذب اليومي)", f"{f(atr)} ({atr / c:.1%})"),
                 ("الحجم مقابل متوسط 20", "غير متاح" if t["rvol"][i] is None else f"{t['rvol'][i]:.1f}x"),
                 ("متوسط قيمة التداول اليومية", f(val, 0) if val else "غير متاح"),
                 ("أعلى / أدنى سنة", f"{f(max(b['h'][-250:]))} / {f(min(b['l'][-250:]))}")):
        print(f"| {k} | {v} |")
    lv = levels(b, atr)
    print("\nالمقاومات: " + (" ، ".join(f"{p:,.2f} ({n}×)" for p, n in lv if p > c)[:200] or "لا توجد فوق السعر"))
    print("الدعوم: " + (" ، ".join(f"{p:,.2f} ({n}×)" for p, n in reversed(lv) if p <= c)[:200] or "لا توجد تحت السعر"))
    print("\n## الاستراتيجيات عند هذا الإغلاق")
    hit = False
    for k, (title, entry, _, tgt) in STRATS.items():
        if k == "trend200":
            continue
        s = entry(b, t, i)
        if s is None or s >= c:
            print(f"- ❌ {title}: الشروط غير متحققة")
            continue
        hit = True
        r = c - s
        goal = "الهدف" if tgt else "لا هدف ثابت، والخروج حسب القاعدة. مستوى 2R للمقارنة"
        print(f"- ✅ {title}: مرجع الدخول {f(c)}، الوقف {f(s)} (مخاطرة {r / c:.1%})، {goal} {f(c + 2 * r)}")
    if not hit:
        print("\nلا توجد إشارة. عدم الدخول قرار صحيح.")
    else:
        print("\nتحقق الشروط ليس توصية: اختبر الاستراتيجية بأمر backtest، واحسب الكمية بأمر size.")


# ست استراتيجيات تُختبر على السهم نفسه، واختيار أفضلها يضخّم الحظ.
# لذلك حد الدلالة 2.64 (0.05 مقسومة على 6) وليس 2.
T_MIN = 2.64
MIN_TRADES = 30


def verdict(full, first, second):
    if full["n"] < MIN_TRADES:
        return "small", "عينة صغيرة"
    if full["avg"] <= 0:
        return "lose", "خاسرة"
    if first["avg"] > 0 and second["avg"] > 0:
        return ("ok", "مدعومة") if full["t"] >= T_MIN else ("maybe", "رابحة وغير مثبتة")
    return "unstable", "غير مستقرة"


def signals(b, t, i):
    """الوقف لكل استراتيجية تحققت شروط دخولها عند إغلاق اليوم i. متابعة الاتجاه حالة مستمرة، فلا تُعد إشارة."""
    out = {}
    for k, (_, entry, _, _) in STRATS.items():
        s = entry(b, t, i) if k != "trend200" else None
        if s is not None and s < b["c"][i]:
            out[k] = s
    return out


def opinion(b, t, res):
    """الرأي الآلي وسببه، مع حكم كل استراتيجية والإشارات القائمة."""
    i = len(b["c"]) - 1
    v = {k: verdict(res["all"][k], res["a"][k], res["b"][k]) for k in STRATS}
    sig = signals(b, t, i)
    ok_ = [k for k in STRATS if v[k][0] == "ok"]
    maybe = [k for k in STRATS if v[k][0] == "maybe"]
    names = lambda ks: "، ".join(STRATS[k][0] for k in ks)
    down = t["s200"][i] and b["c"][i] < t["s200"][i]
    good_now = [k for k in sig if k in ok_]
    maybe_now = [k for k in sig if k in maybe]
    if good_now and not down:
        op, why = "مرشح لصفقة", f"إشارة قائمة من استراتيجية مدعومة على هذا السهم: {names(good_now)}."
    elif sig and not good_now and not maybe_now:
        op, why = "لا تدخل", f"توجد إشارة ({names(sig)})، لكن اختبارها على هذا السهم لا يكفي لدعمها."
    elif good_now or maybe_now:
        op, why = "مراقبة أو صفقة ورقية", f"الإشارة ({names(good_now + maybe_now)}) ربحت تاريخياً، " + (
            "لكن السعر تحت متوسط 200." if down else "لكن الدليل لا يكفي لاستبعاد الحظ.")
    elif ok_ or maybe:
        op, why = "انتظار", f"لا إشارة عند هذا الإغلاق. ما يستحق المتابعة: {names(ok_ + maybe)}."
    else:
        op, why = "لا يناسب المضاربة بهذه القواعد", "لم تثبت أي استراتيجية من الست ربحاً مستقراً عليه."
    return op, why, v, sig


def cmd_report(a):
    b = load(a.csv)
    t = indicators(b)
    i = len(b["c"]) - 1
    c = b["c"][i]
    name = a.name or a.csv.replace("\\", "/").split("/")[-1].rsplit(".", 1)[0]
    cost = (a.fee + a.slippage) / 100
    res = backtest(b, cost, list(STRATS))
    age = (dt.date.today() - b["d"][i]).days
    op, why, v, sig = opinion(b, t, res)
    names = lambda ks: "، ".join(STRATS[k][0] for k in ks)
    down = t["s200"][i] and c < t["s200"][i]
    beat = [k for k in STRATS if res["all"][k]["cagr"] > res["all"]["hold"][0]]
    h = res["all"]["hold"]
    vs = (f"تفوقت على الاحتفاظ في العائد: {names(beat)}." if beat else "لم تتفوق أي استراتيجية على الاحتفاظ في العائد.")
    old = f"البيانات عمرها {age} يوماً، فالرأي يصف ذلك التاريخ ولا يصلح لصفقة اليوم." if age > 5 else ""

    print(f"# تقرير {name}\n**الرأي الآلي: {op}.** {why}\n{vs}")
    if old:
        print("⚠️ " + old)
    print(f"\nالتكلفة المحسوبة {cost * 200:.2f}% للصفقة ذهاباً وإياباً. الفترة {res['all']['span'][0]} إلى {res['all']['span'][1]}.\n")
    head = ["الاستراتيجية", "الحكم", "إشارة الآن", "صفقات", "نسبة الربح", "متوسط الصفقة", "النصف الأول", "النصف الثاني", "عائد سنوي", "أقصى هبوط", "t"]
    body = []
    for k in STRATS:
        x = res["all"][k]
        now = f"نعم، وقف {sig[k]:,.2f}" if k in sig else "لا"
        if k == "trend200":
            now = "غير متاح" if t["s200"][i] is None else ("فوق المتوسط" if not down else "تحت المتوسط")
        body.append([STRATS[k][0], v[k][1], now, str(x["n"]), f"{x['win']:.0%}", f"{x['avg']:+.2%}",
                     f"{res['a'][k]['avg']:+.2%}", f"{res['b'][k]['avg']:+.2%}", f"{x['cagr']:+.1%}", f"{x['dd']:.0%}", f"{x['t']:.1f}"])
    body.append(["شراء واحتفاظ", "للمقارنة", "", "1", "", "", "", "", f"{h[0]:+.1%}", f"{h[1]:.0%}", ""])
    print("| " + " | ".join(head) + " |\n" + "|---" * len(head) + "|")
    for r in body:
        print("| " + " | ".join(r) + " |")
    notes = [f"«مدعومة» تعني {MIN_TRADES} صفقة فأكثر، وربحاً في نصفي الفترة، وt لا تقل عن {T_MIN}.",
             "النتائج التاريخية لا تضمن المستقبل، ولا تشمل الأخبار ولا الشرعية ولا السيولة."]
    if not b["ohlc"]:
        notes.append("الملف بلا أعلى وأدنى، فالوقف مفحوص عند الإغلاق فقط والنتائج تقريبية.")
    if not any(b["v"]):
        notes.append("الملف بلا حجم تداول، فشرط الحجم في الاختراق غير مفعّل.")
    print("\n" + "\n".join("- " + x for x in notes) + "\n")
    cmd_analyze(a)
    if a.html:
        lv = levels(b, t["atr"][i])
        up = min((p for p, _ in lv if p > c), default=None)
        dn = max((p for p, _ in lv if p <= c), default=None)
        k = slice(-250, None)
        data = {"d": [str(x) for x in b["d"][k]], "s": [b["c"][k], t["s50"][k], t["s200"][k]],
                "n": ["الإغلاق", "متوسط 50", "متوسط 200"], "up": up, "dn": dn}
        bars = [(STRATS[q][0], res["all"][q]["cagr"]) for q in STRATS] + [("شراء واحتفاظ", h[0])]
        with open(a.html, "w", encoding="utf-8") as fh:
            fh.write(page(name, f"آخر إغلاق {c:,.2f} بتاريخ {b['d'][i]}", op, why, " ".join(x for x in (vs, old) if x),
                          "السعر ومتوسطاه في آخر 250 يوماً", data, "العائد السنوي لكل استراتيجية بعد التكاليف", bars, head, body, notes))
        print(f"\nالصفحة المرئية: {a.html}")


REFS = ("شراء واحتفاظ", "كل الأسهم بالتساوي")


def page(name, sub, op, why, vs, title, data, bars_title, bars, head, body, notes):
    e = html.escape
    top = max(max(x for _, x in bars), 0)
    low = -min(min(x for _, x in bars), 0)
    full = (top + low) or 1
    pad = 18 if low else 0  # مساحة للرقم على يسار الشريط السالب
    unit = (82 - pad) / full
    zero = pad + low * unit
    rows = ""
    for n, x in bars:
        w = abs(x) * unit
        left = zero - w if x < 0 else zero
        lab = f"right:{100 - left + 1:.1f}%" if x < 0 else f"left:{left + w + 1:.1f}%"
        cls = "ref" if n in REFS else ("neg" if x < 0 else "pos")
        rows += (f'<div class="bn">{e(n)}</div><div class="bt" title="{e(n)}: {x:+.1%}"><i style="left:{zero}%"></i>'
                 f'<b class="{cls}" style="left:{left:.1f}%;width:{max(w, .4):.1f}%"></b><span style="{lab}">{x:+.1%}</span></div>')
    table = "<tr>" + "".join(f"<th>{e(x)}</th>" for x in head) + "</tr>"
    table += "".join("<tr>" + "".join(f'<td><bdi dir="{"ltr" if x[:1] in "+-0123456789" else "rtl"}">{e(x)}</bdi></td>' for x in r) + "</tr>" for r in body)
    return (PAGE.replace("@NAME", e(name)).replace("@SUB", e(sub)).replace("@CT", e(title)).replace("@BT", e(bars_title))
            .replace("@LEGEND", "".join(f'<span><i style="background:var(--{v})"></i>{e(n)}</span>' for v, n in zip("abc", data["n"]))).replace("@OP", e(op))
            .replace("@WHY", e(why)).replace("@VS", e(vs)).replace("@BARS", rows).replace("@TABLE", table)
            .replace("@NOTES", "".join(f"<li>{e(x)}</li>" for x in notes))
            .replace("@DATA", json.dumps(data).replace("<", "\\u003c")))


PAGE = """<!DOCTYPE html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>تقرير @NAME</title><style>
:root{color-scheme:light dark;--bg:#f9f9f9;--sf:#fff;--tx:#191919;--t2:#666;--gr:#e7e7e7;--ax:#c2c2c2;--a:#257de0;--b:#f47230;--c:#00b894;--neg:#dc3c3d}
@media(prefers-color-scheme:dark){:root{--bg:#0b0b0b;--sf:#191919;--tx:#efefef;--t2:#9c9c9c;--gr:#303030;--ax:#474747;--a:#338ced;--b:#e76624;--c:#00a888}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:16px/1.7 "Noto Sans Arabic","Segoe UI",Tahoma,sans-serif}
main{max-width:1080px;margin:auto;padding:28px 16px}h1{font-size:26px;margin:0}h2{font-size:18px;margin:32px 0 8px}
.sub,li{color:var(--t2)}.op{font-size:22px;font-weight:700;margin:20px 0 4px}p{margin:0 0 4px;max-width:65ch}
.card{background:var(--sf);border:1px solid var(--gr);border-radius:8px;padding:16px;overflow-x:auto}
.lg{display:flex;flex-wrap:wrap;gap:4px 18px;font-size:14px;color:var(--t2)}.lg i{display:inline-block;width:16px;height:3px;border-radius:2px;margin-inline-end:6px;vertical-align:middle}
svg{display:block;width:100%;height:auto;direction:ltr;touch-action:pan-y}svg text{fill:var(--t2);font-size:12px}
#tip{min-height:26px;font-size:14px;font-variant-numeric:tabular-nums}
.bars{display:grid;grid-template-columns:minmax(110px,auto) 1fr;gap:10px 14px;font-size:14px;align-items:center}
.bt{position:relative;height:20px;direction:ltr}.bt *{position:absolute}.bt i{top:-5px;bottom:-5px;width:1px;background:var(--ax)}
.bt b{top:3px;height:14px;border-radius:0 4px 4px 0;background:var(--a)}.bt .neg{background:var(--neg);border-radius:4px 0 0 4px}.bt .ref{background:var(--t2)}
.bt span{line-height:20px;white-space:nowrap;font-variant-numeric:tabular-nums}
table{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums}th,td{padding:7px 8px;text-align:right;border-bottom:1px solid var(--gr);white-space:nowrap}th{color:var(--t2);font-weight:500}
@media(max-width:600px){.bars{grid-template-columns:1fr;gap:4px}.bt{margin-bottom:10px}}
</style></head><body><main>
<h1>@NAME</h1><div class="sub">@SUB</div>
<div class="op">@OP</div><p>@WHY</p><p>@VS</p>
<h2>@CT</h2><div class="card"><div class="lg">@LEGEND</div><div id="tip" class="sub"></div><svg id="ch" viewBox="0 0 900 340" role="img" aria-label="@CT"></svg></div>
<h2>@BT</h2><div class="card"><div class="bars">@BARS</div></div>
<h2>نتائج الاختبار</h2><div class="card"><table>@TABLE</table></div>
<ul>@NOTES</ul><p class="sub">تحليل تعليمي وليس توصية مرخصة.</p>
</main><script>
const D=@DATA,svg=document.getElementById('ch'),W=Math.max(300,Math.round(svg.getBoundingClientRect().width)),H=W<600?260:340,L=8,R=64,T=10,B=26,n=D.d.length,tip=document.getElementById('tip');
const G=D.log?Math.log:v=>v,U=D.log?Math.exp:v=>v,all=D.s.flat().filter(v=>v!=null).concat([D.up,D.dn].filter(v=>v!=null));let lo=G(Math.min(...all)),hi=G(Math.max(...all)),p=(hi-lo)*.05||1;lo-=p;hi+=p;
const X=i=>L+i*(W-L-R)/(n-1),Y=v=>T+(hi-G(v))*(H-T-B)/(hi-lo),F=v=>v==null?'-':v.toLocaleString('en',{maximumFractionDigits:2});let o='';
for(let k=0;k<5;k++){const v=U(lo+(hi-lo)*(k+.5)/5);o+=`<line x1="${L}" x2="${W-R}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--gr)"/><text x="${W-R+8}" y="${Y(v)+4}">${F(v)}</text>`}
const q=W<600?2:4;for(let k=0;k<=q;k++){const i=Math.round((n-1)*k/q);o+=`<text x="${X(i)}" y="${H-6}" text-anchor="${k==0?'start':k==q?'end':'middle'}">${D.d[i].slice(0,7)}</text>`}
[[D.up,'مقاومة'],[D.dn,'دعم']].forEach(([v,t],k)=>{if(v!=null)o+=`<line x1="${L}" x2="${W-R}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--t2)" stroke-dasharray="5 4"/><text x="${L+4}" y="${Y(v)+(k?14:-5)}">${t} ${F(v)}</text>`});
D.s.map((q,k)=>[q,['--a','--b','--c'][k]]).reverse().forEach(([q,c])=>{let d='',m='M';q.forEach((v,i)=>{if(v==null){m='M';return}d+=m+X(i).toFixed(1)+' '+Y(v).toFixed(1);m='L'});o+=`<path d="${d}" fill="none" stroke="var(${c})" stroke-width="2" stroke-linejoin="round"/>`});
svg.setAttribute('viewBox',`0 0 ${W} ${H}`);svg.innerHTML=o+`<line id="cx" y1="${T}" y2="${H-B}" stroke="var(--ax)"/>`;const cx=document.getElementById('cx');
function show(i){cx.setAttribute('x1',X(i));cx.setAttribute('x2',X(i));tip.textContent=D.d[i]+D.n.map((t,k)=>`، ${t}: ${F(D.s[k][i])}`).join('')}
svg.addEventListener('pointermove',e=>{const r=svg.getBoundingClientRect();show(Math.max(0,Math.min(n-1,Math.round(((e.clientX-r.left)/r.width*W-L)/(W-L-R)*(n-1)))))});show(n-1);
</script></body></html>"""


# ---------- محفظة شهرية: الزخم وفلتر المؤشر ----------
# القرار عند إغلاق آخر يوم في الشهر، والتنفيذ عند إغلاق اليوم التالي.
def load_many(paths):
    """مجلد أو عدة ملفات CSV لكل سهم، أو ملف واحد عريض: Date ثم عمود لكل سهم."""
    files = []
    for p in paths:
        files += sorted(os.path.join(p, f) for f in os.listdir(p) if f.lower().endswith(".csv")) if os.path.isdir(p) else [p]
    if not files:
        sys.exit("لا توجد ملفات CSV.")
    S, vol = {}, {}
    for f in files:
        with open(f, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        cols = [k for k in (rows[0] if rows else {}) if k]
        low = {k.strip().lower() for k in cols}
        if low & set(ALIASES["c"]):
            try:
                b = load(f)
            except SystemExit as x:
                print(f"تنبيه: تخطيت {f}: {x}", file=sys.stderr)
                continue
            k = os.path.basename(f).rsplit(".", 1)[0]
            S[k] = dict(zip(b["d"], b["c"]))
            if any(b["v"]):  # متوسط قيمة التداول لآخر 63 جلسة، معروف في يوم القرار
                vol[k] = dict(zip(b["d"], avg_traded([x * y for x, y in zip(b["c"], b["v"])], 63)))
        elif len(files) == 1 and len(cols) > 2:
            dc = next((k for k in cols if k.strip().lower() in ALIASES["date"]), cols[0])
            raw = [(r[dc] or "").strip().split("T")[0].split(" ")[0] for r in rows]
            fmt = date_format(raw)
            for k in cols:
                if k == dc:
                    continue
                q = {}
                for r, x in zip(rows, raw):
                    v = num(r[k])
                    try:
                        if v and v > 0:
                            q[dt.datetime.strptime(x, fmt).date()] = v
                    except ValueError:
                        pass
                if q:
                    ds = sorted(q)
                    jump_note(k, ds, [q[d] for d in ds])
                    S[k.strip()] = q
        else:
            print(f"تنبيه: تخطيت {f}: لا يوجد عمود إغلاق.", file=sys.stderr)
    days = sorted(set().union(*S.values())) if S else []
    px, seen = {}, {}
    for k, q in S.items():
        out, age, last, n = [], [], None, None
        for i, d in enumerate(days):
            if d in q:
                last, n = q[d], i
            out.append(last)
            age.append(None if n is None else i - n)
        px[k], seen[k] = out, age
    return days, px, seen, vol


def month_ends(days):
    return [i for i in range(len(days) - 1) if (days[i].year, days[i].month) != (days[i + 1].year, days[i + 1].month)]


def simulate(px, targets, cost, lo, hi):
    """targets: {يوم القرار: {سهم: وزن}}. الباقي نقد بعائد صفر. يعيد المنحنى وعدد الأيام التي جرى فيها تداول."""
    due = {i + 1: w for i, w in targets.items()}
    before = [i for i in due if i <= lo]
    pos, cash, curve, deals = {}, 1.0, [], 0
    for i in range(lo, hi):
        if i > lo:
            for k in pos:
                pos[k] *= px[k][i] / px[k][i - 1]
        w = due[max(before)] if i == lo and before else due.get(i)
        if w is not None:
            tot = cash + sum(pos.values())
            moved = sum(abs(w.get(k, 0) * tot - pos.get(k, 0)) for k in set(w) | set(pos))
            deals += moved > 0.02 * tot
            tot -= cost * moved
            pos = {k: x * tot for k, x in w.items() if x}
            cash = tot - sum(pos.values())
        curve.append(cash + sum(pos.values()))
    return curve, deals


def perf(curve, days, lo, hi):
    y = max((days[hi - 1] - days[lo]).days / 365.25, 1e-9)
    return (curve[-1] / curve[0]) ** (1 / y) - 1, maxdd(curve)


def ranks(px, seen, ends, k, liquid=None):
    """زخم 12-1 عند نهاية الشهر k: من قبل 12 شهراً إلى قبل شهر واحد."""
    a, b, now = ends[k - 12], ends[k - 1], ends[k]
    r = {s: p[b] / p[a] - 1 for s, p in px.items() if p[a] and seen[s][now] <= 5 and seen[s][a] <= 5
         and (liquid is None or liquid(s, now))}
    return sorted(r.items(), key=lambda x: -x[1])


def pick(rank, px, now, top, trend):
    keep = [s for s, _ in rank[:top]]
    if trend:
        keep = [s for s in keep if now >= 199 and None not in px[s][now - 199:now + 1]
                and px[s][now] > st.mean(px[s][now - 199:now + 1])]
    return keep


def sample(days, lo, hi, curves):
    """نقطة لكل أسبوع تقريباً حتى تبقى الصفحة خفيفة."""
    step = max((hi - lo) // 400, 1)
    ix = list(range(0, hi - lo, step))
    if ix[-1] != hi - lo - 1:
        ix.append(hi - lo - 1)
    return [str(days[lo + j]) for j in ix], [[c[j] / c[0] for j in ix] for c in curves]


def cmd_momentum(a):
    days, px, seen, vol = load_many(a.paths)
    top, n = a.top, len(days)
    if top < 1:
        sys.exit("عدد الأسهم --top يجب أن يكون 1 فأكثر.")
    if len(px) < 2 * top:
        sys.exit(f"لاختيار {top} أحتاج {2 * top} أسهم على الأقل، والموجود {len(px)}. الأفضل 20 فأكثر.")
    ends = month_ends(days)
    if len(ends) < 14:
        sys.exit("أحتاج 14 شهراً مكتملاً على الأقل للترتيب، وخمس سنوات للاختبار.")
    cost = (a.fee + a.slippage) / 100
    today = dt.date.today()
    closed = (today.year, today.month) != (days[-1].year, days[-1].month)
    live = ends + [n - 1]  # آخر يوم: قرار نهائي إن انتهى شهره، وإلا معاينة
    liquid = None
    if a.min_value:
        if not vol:
            sys.exit("شرط السيولة يحتاج ملفاً لكل سهم فيه عمود Volume.")
        liquid = lambda s, i: (vol.get(s, {}).get(days[i - seen[s][i]]) or 0) >= a.min_value
    R = {k: ranks(px, seen, live, k, liquid) for k in range(12, len(live))}
    ok_k = [k for k in R if len(R[k]) >= 2 * top]
    if not ok_k:
        sys.exit("لا يوجد شهر فيه عدد كافٍ من الأسهم ذات تاريخ سنة كاملة.")
    book = {k: pick(R[k], px, live[k], top, a.trend_filter) for k in ok_k}
    last = len(live) - 1
    if last not in book:
        sys.exit("الأسهم ذات البيانات الحديثة لا تكفي للترتيب الآن.")
    age = (today - days[-1]).days
    state = "قرار آخر الشهر" if closed else "معاينة قبل نهاية الشهر، والقرار عند آخر إغلاق فيه"
    prev = book.get(last - 1, [])
    buy = [s for s in book[last] if s not in prev]
    sell = [s for s in prev if s not in book[last]]

    print(f"# الزخم الشهري: أقوى {top} من {len(R[last])} سهماً\n{state}، بتاريخ {days[-1]}.")
    if age > 5:
        print(f"⚠️ البيانات عمرها {age} يوماً. لا تنفذ عليها.")
    print(f"\nالمحفظة: **{'، '.join(book[last]) or 'نقد'}**، وزن كل سهم {1 / top:.0%}"
          + (f"، والباقي نقد {1 - len(book[last]) / top:.0%}." if len(book[last]) < top else "."))
    print(f"مقارنة بالشهر السابق: شراء {'، '.join(buy) or 'لا شيء'} | بيع {'، '.join(sell) or 'لا شيء'}")
    print("\n| الترتيب | السهم | زخم 12-1 | ضمن المحفظة |\n|---|---|---|---|")
    for j, (s, r) in enumerate(R[last][:max(2 * top, 10)], 1):
        print(f"| {j} | {s} | {r:+.0%} | {'نعم' if s in book[last] else 'لا'} |")

    hist = [k for k in ok_k if k < len(ends)]
    if len(hist) < 24:
        print("\nالتاريخ أقل من سنتين بعد فترة الترتيب، فلا يوجد اختبار. الترتيب وحده لا يثبت شيئاً.")
        return
    mom = {live[k]: {s: 1 / top for s in book[k]} for k in hist}
    equal = {live[k]: {s: 1 / len(R[k]) for s, _ in R[k]} for k in hist}
    lo = live[hist[0]] + 1
    cut = lo + (n - lo) // 2
    spans = (("الفترة كاملة", lo, n), ("النصف الأول", lo, cut), ("النصف الثاني", cut, n))
    res, curves = [], None
    for title, x, y in spans:
        cm, _ = simulate(px, mom, cost, x, y)
        ce, _ = simulate(px, equal, cost, x, y)
        curves = curves or (cm, ce)
        res.append((title, days[x], days[y - 1], perf(cm, days, x, y), perf(ce, days, x, y)))

    # هل الترتيب أفضل من اختيار عشوائي للعدد نفسه؟ قبل التكاليف، وبلا فلتر الاتجاه
    rnd, legs = random.Random(7), []
    for k in hist:
        i, j = live[k] + 1, min(live[k + 1] + 1, n - 1)
        if j > i:
            legs.append(([px[s][j] / px[s][i] for s, _ in R[k]]))
    real = sum(math.log(sum(g[:top]) / top) for g in legs)
    luck = sum(sum(math.log(sum(rnd.sample(g, top)) / top) for g in legs) >= real for _ in range(1000)) / 1000

    years = (days[-1] - days[lo]).days / 365.25
    beats = all(r[3][0] > r[4][0] for r in res)
    if len(R[last]) < 15 or years < 5:
        op, why = "عينة صغيرة", f"{len(R[last])} سهماً و{years:.1f} سنة. الحد الأدنى للحكم 15 سهماً و5 سنوات."
    elif beats and luck <= 0.05:
        op, why = "الزخم مدعوم على هذه القائمة", "تفوق على شراء كل الأسهم بالتساوي في نصفي الفترة، وعلى 95% فأكثر من الاختيارات العشوائية."
    elif res[0][3][0] > res[0][4][0]:
        op, why = "الزخم غير مثبت على هذه القائمة", "تفوق في المجموع، لكن ليس في النصفين معاً أو قد يكون حظاً."
    else:
        op, why = "الزخم لا يعمل على هذه القائمة", "شراء كل الأسهم بالتساوي كان أفضل."
    print(f"\n## الاختبار: {op}\n{why}\n")
    head = ["الفترة", "من", "إلى", "الزخم سنوياً", "أقصى هبوط للزخم", "كل الأسهم بالتساوي", "أقصى هبوط لها"]
    body = [[t, str(x), str(y), f"{m[0]:+.1%}", f"{m[1]:.0%}", f"{e[0]:+.1%}", f"{e[1]:.0%}"] for t, x, y, m, e in res]
    print("| " + " | ".join(head) + " |\n" + "|---" * len(head) + "|")
    for r in body:
        print("| " + " | ".join(r) + " |")
    notes = [f"اختيارات عشوائية عادلت الترتيب أو تفوقت عليه: {luck:.1%} من 1000.",
             f"التكلفة {cost * 100:.2f}% لكل جهة على كل ما يُباع ويُشترى.",
             "إذا اخترت القائمة اليوم من شركات ناجحة فالنتيجة أعلى من الواقع، لأنك تعرف من نجا.",
             "لا يوجد وقف خسارة في هذه الاستراتيجية. الخروج عند مراجعة الشهر فقط."]
    if a.min_value:
        notes.append(f"القائمة في كل شهر تقتصر على ما بلغ متوسط تداوله {a.min_value:,.0f} يومياً في آخر 63 جلسة.")
    if a.trend_filter:
        notes[0] += " هذا الفحص لترتيب الزخم وحده، دون فلتر متوسط 200."
    print("\n" + "\n".join("- " + x for x in notes))
    if a.html:
        d, (m, e) = sample(days, lo, n, curves)
        data = {"d": d, "s": [m, e], "n": ["الزخم", "كل الأسهم بالتساوي"], "up": None, "dn": None, "log": True}
        with open(a.html, "w", encoding="utf-8") as fh:
            fh.write(page("الزخم الشهري", f"{state}، بتاريخ {days[-1]}", "المحفظة: " + ("، ".join(book[last]) or "نقد"),
                          f"{op}. {why}", f"البيانات عمرها {age} يوماً، فلا تنفذ عليها." if age > 5 else "",
                          "نمو ريال واحد بعد التكاليف (مقياس لوغاريتمي)", data,
                          "زخم آخر سنة دون آخر شهر", R[last][:max(2 * top, 10)], head, body, notes))
        print(f"\nالصفحة المرئية: {a.html}")


def cmd_index(a):
    b = load(a.csv)
    days, c, n = b["d"], b["c"], len(b["c"])
    ma = sma(c, a.ma)
    if ma[-1] is None:
        sys.exit(f"أحتاج {a.ma} يوماً على الأقل، والموجود {n}.")
    ends = month_ends(days)
    today = dt.date.today()
    closed = (today.year, today.month) != (days[-1].year, days[-1].month)
    known = [i for i in ends if ma[i] is not None]
    dec = n - 1 if closed or not known else known[-1]
    on = c[dec] > ma[dec]
    age = (today - days[-1]).days
    print(f"# فلتر المؤشر: {a.name or a.csv}")
    if age > 5:
        print(f"⚠️ البيانات عمرها {age} يوماً. لا تبنِ عليها قراراً اليوم.")
    op = "السوق فوق المتوسط: الشراء مسموح" if on else "السوق تحت المتوسط: نقد"
    print(f"**{op}.** آخر قرار شهري بتاريخ {days[dec]}.")
    print(f"آخر إغلاق {c[-1]:,.2f}، ومتوسط {a.ma} يوماً {ma[-1]:,.2f}، والفرق {c[-1] / ma[-1] - 1:+.1%}.")
    if not closed and (c[-1] > ma[-1]) != on:
        print("تنبيه: الوضع اليوم عكس قرار الشهر. القاعدة تنتظر آخر إغلاق في الشهر.")
    if len(known) < 24:
        print("\nالتاريخ لا يكفي للاختبار (سنتان بعد أول متوسط).")
        return
    cost = (a.fee + a.slippage) / 100
    px = {"x": c}
    rule = {i: {"x": 1.0 if c[i] > ma[i] else 0.0} for i in known}
    keep = {known[0]: {"x": 1.0}}
    lo = known[0] + 1
    cut = lo + (n - lo) // 2
    res, curves, deals = [], None, 0
    for title, x, y in (("الفترة كاملة", lo, n), ("النصف الأول", lo, cut), ("النصف الثاني", cut, n)):
        f, d = simulate(px, rule, cost, x, y)
        h, _ = simulate(px, keep, cost, x, y)
        if curves is None:
            curves, deals = (f, h), d
        res.append((title, days[x], days[y - 1], perf(f, days, x, y), perf(h, days, x, y)))
    years = (days[-1] - days[lo]).days / 365.25
    safer = all(r[3][1] > 0.75 * r[4][1] for r in res)
    gain = res[0][3][0] - res[0][4][0]
    if years < 8:
        verdict_, why = "عينة صغيرة", f"{years:.1f} سنة فقط. يحتاج الفلتر 8 سنوات على الأقل ليمر بسوق هابط."
    elif safer:
        verdict_, why = "الفلتر خفف الهبوط", f"قلل أقصى هبوط بالربع فأكثر في نصفي الفترة، وفرق العائد السنوي {gain:+.1%}."
    else:
        verdict_, why = "الفلتر غير مثبت على هذا المؤشر", f"لم يقلل الهبوط بوضوح في النصفين معاً، وفرق العائد السنوي {gain:+.1%}."
    print(f"\n## الاختبار: {verdict_}\n{why}\n")
    head = ["الفترة", "من", "إلى", "الفلتر سنوياً", "أقصى هبوط للفلتر", "الاحتفاظ سنوياً", "أقصى هبوط للاحتفاظ"]
    body = [[t, str(x), str(y), f"{f[0]:+.1%}", f"{f[1]:.0%}", f"{h[0]:+.1%}", f"{h[1]:.0%}"] for t, x, y, f, h in res]
    print("| " + " | ".join(head) + " |\n" + "|---" * len(head) + "|")
    for r in body:
        print("| " + " | ".join(r) + " |")
    notes = [f"عدد مرات الدخول والخروج: {deals} خلال {years:.0f} سنة. التكلفة {cost * 100:.2f}% للجهة.",
             "النقد محسوب بعائد صفر، والتوزيعات غير محسوبة إن كان ملف المؤشر سعرياً فقط.",
             "المؤشر نفسه لا يُشترى. التنفيذ يكون بصندوق يتبعه، أو باستخدام القرار إذناً للمضاربة على الأسهم."]
    print("\n" + "\n".join("- " + x for x in notes))
    if a.html:
        d, (f, h) = sample(days, lo, n, curves)
        data = {"d": d, "s": [f, h], "n": ["مع الفلتر", "احتفاظ"], "up": None, "dn": None, "log": True}
        bars = [("مع الفلتر", res[0][3][1]), ("شراء واحتفاظ", res[0][4][1])]
        with open(a.html, "w", encoding="utf-8") as fh:
            fh.write(page(f"فلتر المؤشر: {a.name or a.csv}", f"آخر إغلاق {c[-1]:,.2f} بتاريخ {days[-1]}", op, f"{verdict_}. {why}",
                          f"البيانات عمرها {age} يوماً، فلا تبنِ عليها قراراً اليوم." if age > 5 else "",
                          "نمو ريال واحد بعد التكاليف (مقياس لوغاريتمي)", data, "أقصى هبوط", bars, head, body, notes))
        print(f"\nالصفحة المرئية: {a.html}")


def cmd_size(a):
    if not 0 < a.stop < a.entry:
        sys.exit("الوقف يجب أن يكون أقل من سعر الدخول (الأداة للشراء فقط).")
    if a.target is not None and a.target <= a.entry:
        sys.exit("الهدف يجب أن يكون أعلى من سعر الدخول.")
    if a.capital <= 0 or not 0 < a.risk <= 100 or not 0 < a.max_position <= 100:
        sys.exit("راجع رأس المال والنسب: المخاطرة وسقف الصفقة بين 0 و100.")
    k = (a.fee + a.slippage) / 100
    loss1 = a.entry - a.stop + k * (a.entry + a.stop)
    budget = a.capital * a.risk / 100
    by_risk = math.floor(budget / loss1)
    by_cap = math.floor(a.capital * a.max_position / 100 / (a.entry * (1 + k)))
    q = min(by_risk, by_cap)
    print("# حجم الصفقة\n| البند | القيمة |\n|---|---|")
    print(f"| أقصى خسارة مسموحة ({a.risk}%) | {budget:,.2f} |")
    print(f"| الخسارة للسهم عند الوقف شاملة التكاليف | {loss1:,.3f} |")
    print(f"| **الكمية** | **{q:,}** |")
    print(f"| قيمة الصفقة | {q * a.entry:,.2f} ({q * a.entry / a.capital:.0%} من رأس المال) |")
    print(f"| الخسارة الفعلية عند الوقف | {q * loss1:,.2f} |")
    if a.target:
        g = a.target - a.entry - k * (a.entry + a.target)
        if g <= 0:
            print("\n⛔ التكاليف تلتهم الهدف كاملاً. لا تدخل.")
            return
        rr = g / loss1
        print(f"| الربح الصافي عند الهدف | {q * g:,.2f} |")
        print(f"| العائد إلى المخاطرة بعد التكاليف | {rr:.2f} |")
        print(f"| نسبة الفوز اللازمة للتعادل | {1 / (1 + rr):.0%} |")
        if rr < 1.5:
            print("\n⚠️ العائد إلى المخاطرة أقل من 1.5 بعد التكاليف. الأفضل تركها.")
    if q == 0:
        print("\n⛔ الكمية صفر: الوقف بعيد أو رأس المال صغير لهذه الصفقة.")
    elif by_cap < by_risk:
        print(f"\nالكمية مقيدة بسقف {a.max_position}% للصفقة، لا بالمخاطرة (المخاطرة وحدها تسمح بـ {by_risk:,}).")
    gap = a.entry * (1 - a.gap / 100)
    print(f"\nفجوة هبوط {a.gap:g}% (الوقف لا يحمي منها): خسارة تقارب "
          f"{q * (a.entry - gap + k * (a.entry + gap)):,.2f} أي {q * (a.entry - gap + k * (a.entry + gap)) / a.capital:.1%} من رأس المال.")


def cmd_expectancy(a):
    p = a.win / 100
    if not 0 <= p <= 1 or a.avg_win <= 0 or a.avg_loss <= 0 or not 0 < a.risk < 100:
        sys.exit("راجع المدخلات: نسبة الفوز 0–100، ومتوسط الربح والخسارة موجبان بوحدة R.")
    e = p * a.avg_win - (1 - p) * a.avg_loss
    rnd = random.Random(7)
    ends, dds = [], []
    for _ in range(5000):
        eq, curve = 1.0, [1.0]
        for _ in range(a.trades):
            eq *= max(1 + a.risk / 100 * (a.avg_win if rnd.random() < p else -a.avg_loss), 0)
            curve.append(eq)
        ends.append(eq)
        dds.append(maxdd(curve))
    ends.sort()
    dds.sort()
    streak, s = [], None
    for _ in range(5000):
        m = s = 0
        for _ in range(a.trades):
            s = 0 if rnd.random() < p else s + 1
            m = max(m, s)
        streak.append(m)
    print(f"# التوقع الرياضي\nمتوسط الصفقة: **{e:+.2f}R**، وكل R = {a.risk}% من رأس المال.")
    print(f"نسبة الفوز اللازمة للتعادل: {a.avg_loss / (a.avg_win + a.avg_loss):.0%}")
    print(f"\nمحاكاة 5000 مسار، كل مسار {a.trades} صفقة:\n| | |\n|---|---|")
    print(f"| النتيجة الوسطى | {ends[2500] - 1:+.0%} |")
    print(f"| أسوأ 5% من المسارات | {ends[250] - 1:+.0%} أو أسوأ |")
    print(f"| احتمال الانتهاء بخسارة | {sum(x < 1 for x in ends) / 5000:.0%} |")
    print(f"| أقصى هبوط وسطي | {dds[2500]:.0%} |")
    print(f"| احتمال هبوط 20% أو أكثر في الطريق | {sum(x <= -.2 for x in dds) / 5000:.0%} |")
    print(f"| أطول سلسلة خسائر متوقعة | {st.median(streak):.0f} متتالية |")
    if e <= 0:
        print("\n⛔ التوقع سالب: زيادة الصفقات تزيد الخسارة، وإدارة رأس المال لا تصلحه.")


def cmd_journal(a):
    """أعمدة: date,symbol,setup,entry,stop,exit,shares,fees,followed_plan(1/0)"""
    with open(a.csv, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    T = []
    for n, r in enumerate(rows, 2):
        v = {k: num(r.get(k)) for k in ("entry", "stop", "exit", "shares", "fees")}
        if None in (v["entry"], v["stop"], v["exit"], v["shares"]):
            print(f"تجاهلت السطر {n}: صفقة مفتوحة أو رقم ناقص.", file=sys.stderr)
            continue
        if v["stop"] >= v["entry"]:
            print(f"تجاهلت السطر {n}: الوقف المبدئي ليس تحت الدخول.", file=sys.stderr)
            continue
        pnl = (v["exit"] - v["entry"]) * v["shares"] - (v["fees"] or 0)
        T.append({"pnl": pnl, "R": pnl / ((v["entry"] - v["stop"]) * v["shares"]),
                  "setup": (r.get("setup") or "غير محدد").strip(),
                  "plan": {"1": "التزمت بالخطة", "0": "خالفت الخطة"}.get((r.get("followed_plan") or "").strip(), "غير مسجل")})
    if not T:
        sys.exit("لا توجد صفقات مكتملة.")

    def line(name, x):
        R = [k["R"] for k in x]
        w = [k for k in R if k > 0]
        ls = [k for k in R if k <= 0]
        print(f"| {name} | {len(x)} | {len(w) / len(x):.0%} | {st.mean(w) if w else 0:.2f}R | "
              f"{st.mean(ls) if ls else 0:.2f}R | {st.mean(R):+.2f}R | {sum(k['pnl'] for k in x):+,.0f} |")

    print("# دفتر الصفقات\n| | صفقات | فوز | متوسط الربح | متوسط الخسارة | متوسط الصفقة | الصافي |\n|---|---|---|---|---|---|---|")
    line("**الكل**", T)
    for key in ("setup", "plan"):
        for g in sorted({x[key] for x in T}):
            line(g, [x for x in T if x[key] == g])
    big = [x for x in T if x["R"] < -1.2]
    if big:
        print(f"\n⚠️ {len(big)} صفقة خسرت أكثر من 1.2R: وقف لم يُنفّذ أو حُرّك أو فجوة سعرية. راجعها أولاً.")
    if len(T) < 100:
        print(f"\nالعدد {len(T)} صفقة. " + (
            "هذا يقيس التزامك فقط. لا تحكم على الربح قبل 60 صفقة، والأفضل 100." if len(T) < 60 else
            "مؤشر أولي. الحكم الأقوى بعد 100 صفقة."))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)

    def costs(q):
        q.add_argument("--fee", type=float, default=FEE, help="عمولة الجهة الواحدة %% شاملة الضريبة")
        q.add_argument("--slippage", type=float, default=SLIP, help="انزلاق سعري للجهة %%")

    q = s.add_parser("size", help="كمية الأسهم حسب المخاطرة")
    q.add_argument("--capital", type=float, required=True)
    q.add_argument("--entry", type=float, required=True)
    q.add_argument("--stop", type=float, required=True)
    q.add_argument("--target", type=float)
    q.add_argument("--risk", type=float, default=0.5, help="%% من رأس المال (الافتراضي 0.5)")
    q.add_argument("--max-position", type=float, default=20, help="سقف قيمة الصفقة %%")
    q.add_argument("--gap", type=float, default=10, help="فجوة هبوط للاختبار %%")
    costs(q)
    q.set_defaults(fn=cmd_size)
    q = s.add_parser("expectancy", help="هل النظام رابح رياضياً؟")
    q.add_argument("--win", type=float, required=True, help="نسبة الفوز %%")
    q.add_argument("--avg-win", type=float, required=True, help="متوسط الربح بوحدة R")
    q.add_argument("--avg-loss", type=float, default=1.0)
    q.add_argument("--risk", type=float, default=0.5)
    q.add_argument("--trades", type=int, default=100)
    q.set_defaults(fn=cmd_expectancy)
    q = s.add_parser("analyze", help="قراءة فنية لملف أسعار يومي")
    q.add_argument("csv")
    q.set_defaults(fn=cmd_analyze)
    q = s.add_parser("report", help="تقرير شامل: كل الاستراتيجيات والتحليل والرأي")
    q.add_argument("csv")
    q.add_argument("--name", help="اسم السهم في التقرير")
    q.add_argument("--html", help="مسار صفحة مرئية بالرسوم")
    costs(q)
    q.set_defaults(fn=cmd_report)
    q = s.add_parser("momentum", help="الزخم الشهري: ترتيب عدة أسهم واختبارها")
    q.add_argument("paths", nargs="+", help="مجلد، أو ملفات CSV، أو ملف واحد فيه عمود لكل سهم")
    q.add_argument("--top", type=int, default=5, help="عدد الأسهم المختارة")
    q.add_argument("--min-value", type=float, default=0, help="أدنى متوسط قيمة تداول يومية، مثل 5000000")
    q.add_argument("--trend-filter", action="store_true", help="استبدل السهم تحت متوسط 200 بنقد")
    q.add_argument("--html", help="مسار صفحة مرئية")
    costs(q)
    q.set_defaults(fn=cmd_momentum)
    q = s.add_parser("index", help="فلتر المؤشر: هل السوق فوق متوسط 200؟")
    q.add_argument("csv")
    q.add_argument("--name")
    q.add_argument("--ma", type=int, default=200)
    q.add_argument("--html", help="مسار صفحة مرئية")
    costs(q)
    q.set_defaults(fn=cmd_index)
    q = s.add_parser("backtest", help="اختبار الاستراتيجيات على ملف أسعار")
    q.add_argument("csv")
    q.add_argument("--strategy", choices=["all", *STRATS], default="all")
    costs(q)
    q.set_defaults(fn=cmd_backtest)
    q = s.add_parser("journal", help="إحصاءات دفتر الصفقات")
    q.add_argument("csv")
    q.set_defaults(fn=cmd_journal)
    a = p.parse_args()
    try:
        a.fn(a)
    except FileNotFoundError as x:
        sys.exit(f"الملف غير موجود: {x.filename}")
    except BrokenPipeError:
        sys.stderr.close()


if __name__ == "__main__":
    main()
