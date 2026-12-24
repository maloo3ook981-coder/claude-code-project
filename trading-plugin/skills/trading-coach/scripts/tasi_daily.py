#!/usr/bin/env python3
"""ملخص السوق السعودي الكامل في أمر واحد: السوق، ثم المضاربة (القواعد الأربعة والاستراتيجيات الست) بأهدافها،
ثم الاستثمار (فلتر تاسي) بأسعار شرائه وأهدافه. نحو دقيقة، وملخص السوق يُطبع أولاً.

python3 tasi_daily.py --html tasi.html           # آخر جلسة مكتملة
python3 tasi_daily.py --today --html tasi.html   # للتشغيل المجدول: يتوقف إن لم تكن اليوم جلسة أو لم يصل إغلاقها

رموز الخروج: 0 تم، 3 لم يصل الإغلاق بعد فأعد المحاولة، 4 لا جلسة اليوم.
الشروط كلها في check_stock.py وtasi_funnel.py، وهنا الجمع وحساب المستويات والعرض فقط.
"""
import argparse
import datetime as dt
import html
import json
import os
import re
import statistics as st
import sys
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_stock as cs  # noqa: E402
import tasi_funnel as tf  # noqa: E402
import zones  # noqa: E402
import trade_tool as tt  # noqa: E402

RIYADH = dt.timezone(dt.timedelta(hours=3))
CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{}?range={}&interval=1d"
OTHERS = (("9400.SR", "صندوق فالكم للأسهم السعودية"), ("BZ=F", "نفط برنت $"), ("GC=F", "الذهب $"), ("^GSPC", "S&P 500"))
YEAR = 2027  # سنة الأساس في فلتر تاسي 4.2، ولا تُنقل إلا بقرار المستخدم
PREMIUM = 4  # عدد محللي EPS 2027E غير منشور، فالعلاوة 4% كما في الفلتر
# نسبة الصفقات التي بلغت 2R و3R قبل الوقف أو خروج متوسط 100، بالشروط الأربعة على تاسي 2015–2026
HIT = {"turtle": (.44, .37), "breakout": (.44, .35), "pullback": (.35, .29), "rsi2": (.31, .23), "squeeze": (.48, .40)}
EXITS = {"turtle": "إغلاق تحت قاع 20 يوماً", "breakout": "إغلاق تحت قاع 10 أيام", "pullback": "هدف 2R نفسه",
         "rsi2": "إغلاق فوق متوسط 5 أو بعد 10 أيام", "squeeze": "إغلاق تحت متوسط 20"}
TARGET_NOTE = ("هدفا 2R و3R للمتابعة وليسا أمر بيع: في اختبار تاسي 2015–2026 (2,780 صفقة بالشروط الأربعة) بلغ 2R نحو 39% من "
               "الصفقات و3R نحو 32%، والبيع عند 2R خفض متوسط الصفقة من +4.5% إلى +0.7%. الخروج بإغلاق تحت متوسط 100 أو عند الوقف.")
P = lambda x, n=1: "–" if x is None else f"{x:+.{n}%}".replace("-", "−")
N = lambda x: "–" if x is None else f"{x:,.2f}"
W = lambda x, c: "–" if x is None else f"{x:,.2f} ({P(x / c - 1)})"
who = lambda r: f"{r['n']} {r['s']}"


# ---------- السوق ----------
def chart(sym, span):
    q = urllib.request.Request(CHART.format(urllib.parse.quote(sym), span), headers={"User-Agent": "Mozilla/5.0"})
    for k in range(2):
        try:
            with urllib.request.urlopen(q, timeout=20) as r:
                return json.load(r)["chart"]["result"][0]
        except Exception:  # مؤشر متعذر يُكتب «غير متاح» ولا يوقف الملخص
            if k:
                return None


def tasi():
    """آخر قراءة للمؤشر ووقتها. المصدر لا ينشر تاريخه، فلا تغير أسبوعي له."""
    try:
        m = chart("^TASI.SR", "1d")["meta"]
        prev = m.get("previousClose") or m["chartPreviousClose"]
        return {"c": m["regularMarketPrice"], "prev": prev, "at": dt.datetime.fromtimestamp(m["regularMarketTime"], RIYADH),
                "hi": m.get("fiftyTwoWeekHigh"), "lo": m.get("fiftyTwoWeekLow")}
    except (KeyError, TypeError):
        return None


def other(sym, name):
    """المصدر يترك أحياناً إغلاق جلسة فارغاً، فتُحسب المدد بعدد الجلسات. الفارغ لا يُستبدل بإغلاق أقدم."""
    h = chart(sym, "3mo")
    try:
        off = h["meta"].get("gmtoffset", 0)
        x = [(dt.datetime.fromtimestamp(t + off, dt.timezone.utc).date(), c)
             for t, c in zip(h["timestamp"], h["indicators"]["quote"][0]["close"])]
        while x and not x[-1][1]:
            x.pop()
        day, c = x[-1]
        prev = x[-2][1]
        if not prev:
            q = (chart(sym, "1d") or {"meta": {}})["meta"]
            prev = q.get("previousClose") if q.get("regularMarketPrice") and abs(q["regularMarketPrice"] / c - 1) < .02 else None
        first = next(y for _, y in x if y)
        return [name, N(c), P(c / prev - 1, 2) if prev else "–", P(c / x[-6][1] - 1) if x[-6][1] else "–", P(c / first - 1), str(day)]
    except (KeyError, TypeError, IndexError, StopIteration):
        return [name, "غير متاح", "–", "–", "–", "–"]


def gate_day(ix, now):
    """للتشغيل المجدول: None إن اكتملت جلسة اليوم، وإلا (رمز الخروج، الرسالة)."""
    if ix and ix["at"].date() != now.date():
        if now.hour < 11 and now.weekday() in (6, 0, 1, 2, 3):
            return 3, "لم تبدأ جلسة اليوم بعد."
        return 4, f"لا جلسة سعودية اليوم {now.date()}. آخر جلسة {ix['at'].date()}."
    if now.time() < dt.time(15, 40):
        return 3, "الجلسة لم تنته بعد، أو لم تمض 20 دقيقة على مزاد الإغلاق."
    return None


def market_tables(res, m, ix):
    good = [r for r in res if "err" not in r and r["d"] == m["d"]]
    med = lambda x: st.median(x) if x else None
    p = [r["p"] for r in good]
    up, dn = sum(x > 0 for x in p), sum(x < 0 for x in p)
    day = ix and str(ix["at"].date()) == m["d"] and ix["at"].time() >= dt.time(15)
    T, rows = [], []
    if day:
        rows.append(["تاسي", N(ix["c"]), P(ix["c"] / ix["prev"] - 1, 2), "–", "–", m["d"]])
    elif ix:
        live = str(ix["at"].date()) > m["d"]
        rows.append(["تاسي" + (" الآن (جلسة غير مكتملة)" if live else ""), N(ix["c"]), P(ix["c"] / ix["prev"] - 1, 2), "–", "–", f"{ix['at']:%Y-%m-%d %H:%M}"])
    else:
        rows.append(["تاسي", "غير متاح", "–", "–", "–", "–"])
    T.append(("المؤشر والمؤثرات", ["", "آخر سعر", "يوم", "أسبوع", "3 أشهر", "التاريخ"], rows + [other(*o) for o in OTHERS]))
    show = lambda k: (lambda x: f"{len(x)}" + (f" ({'، '.join(who(r) for r in x[:6])}{'…' if len(x) > 6 else ''})" if x else ""))([r for r in good if r["x"][k]])
    need = int(m["n"] * cs.BREADTH) + 1 - round(m["up"] * m["n"])
    ok = m["up"] > cs.BREADTH
    T.append(("اتساع السوق", ["المقياس", "القيمة"], [
        ["حالة السوق للمضاربة", "مناسبة للدخول" if ok else f"غير مناسبة. ينقصها نحو {need} سهماً فوق متوسط 200"],
        ["الأسهم السائلة فوق متوسط 200", f"{m['up']:.0%} (الجلسة السابقة {m['up1']:.0%}، والمطلوب أكثر من {cs.BREADTH:.0%})"],
        ["حركة الشركات", f"{up} ارتفعت، {dn} هبطت، {len(p) - up - dn} بلا تغير"], ["وسيط تغير الشركة", P(med(p), 2)],
        ["قيمة تداول الشركات", f"{sum(r['x']['turn'] for r in good) / 1e9:,.2f} مليار ريال تقريباً"],
        *([["بعد تاسي عن قمة سنة / قاعها", f"{P(ix['c'] / ix['hi'] - 1)} / {P(ix['c'] / ix['lo'] - 1)}"]] if ix and ix["hi"] and ix["lo"] else []),
        ["قمة سنة جديدة", show("new_hi")], ["قاع سنة جديد", show("new_lo")]]))
    sec = {}
    for r in good:
        sec.setdefault(r["g"], []).append(r)
    S = sorted(((g, med([r["p"] for r in x]), med([r["x"]["w"] for r in x if r["x"]["w"] is not None]), med([r["x"]["m3"] for r in x if r["x"]["m3"] is not None]),
                 [r["c"] > r["s200"] for r in x if r["s200"]], len(x)) for g, x in sec.items() if len(x) >= 3), key=lambda z: -z[1])
    T.append(("القطاعات (وسيط الشركات)", ["القطاع", "يوم", "أسبوع", "3 أشهر", "فوق متوسط 200", "شركات"],
              [[g, P(a, 2), P(b), P(c), f"{sum(u) / len(u):.0%}" if u else "–", str(n)] for g, a, b, c, u, n in S]))
    h = ["السهم", "القطاع", "الإغلاق", "يوم", "أسبوع", "الحجم مقابل متوسطه"]
    mv = lambda L: [[who(r), r["g"], N(r["c"]), P(r["p"]) + (" راجع إجراء رأس مال" if abs(r["p"]) > .105 else ""), P(r["x"]["w"]),
                     f"{r['x']['rv']:.1f}x" if r["x"]["rv"] else "–"] for r in L]
    o = sorted(good, key=lambda r: -r["p"])
    T += [("الأكثر ارتفاعاً", h, mv(o[:5])), ("الأكثر هبوطاً", h, mv(o[::-1][:5])),
          ("الأعلى قيمة تداول", h, mv(sorted(good, key=lambda r: -r["x"]["turn"])[:7]))]
    wide = "الصعود واسع" if up >= .65 * (up + dn) else "الهبوط واسع" if up <= .35 * (up + dn) else "السوق منقسم"
    head = (f"تاسي {'ارتفع' if ix['c'] > ix['prev'] else 'انخفض'} {abs(ix['c'] / ix['prev'] - 1):.2%} إلى {ix['c']:,.0f}. " if day else "") + \
        f"{wide}: {up} شركة صاعدة مقابل {dn} هابطة. السوق {'مناسب' if ok else 'غير مناسب'} للمضاربة ({m['up']:.0%}، والمطلوب أكثر من {cs.BREADTH:.0%})."
    lost = [r for r in res if "err" in r or r["d"] != m["d"]]
    note = ["أسعار النفط والذهب وS&P 500 قد تكون لحظية إن كانت أسواقها مفتوحة وقت التشغيل."]
    note += [f"لم تدخل في الحساب {len(lost)}: " + "، ".join(who(r) for r in lost[:6]) + "."] if lost else []
    return T, head, [(g, a) for g, a, *_ in S], note


# ---------- المضاربة ----------
def aims(c, stop):
    """الهدفان من سعر الدخول c والوقف. R هي المسافة بينهما."""
    return {"risk": (c - stop) / c, "t2": 3 * c - 2 * stop, "t3": 4 * c - 3 * stop}


trigger = zones.trigger


def trade_tables(f, fin, wait, loose, full, left):
    """full: نتائج check كاملة بالرمز. left: أين خرج السهم من مسار الاستثمار."""
    brief = []
    T = [("القواعد الأربعة: كم بقي بعد كل مرحلة", ["المرحلة", "القاعدة", "بقي", "خرج"], [[a, b, str(n), str(len(o))] for a, b, n, o in f.stages])]
    rows = []
    for r in fin:
        x = full[r["s"]]
        k = max(x["sig"], key=x["sig"].get)
        z = aims(r["c"], x["sig"][k])
        brief.append([who(r), "مضاربة ورقية", N(r["c"]), N(r["c"]), N(x["sig"][k]), f"2R: {W(z['t2'], r['c'])}", f"3R: {W(z['t3'], r['c'])}", f"إشارة {tf.SHORT[k]}"])
        rows.append([who(r), "، ".join(tf.SHORT[j] for j in x["sig"]), N(r["c"]), W(x["sig"][k], r["c"]), W(x["res"], r["c"]), W(z["t2"], r["c"]), W(z["t3"], r["c"]),
                     f"{HIT[k][0]:.0%} / {HIT[k][1]:.0%}", N(r["s100"]), EXITS[k], left(r["s"])])
    T.append(("مرشحو المضاربة: الدخول والوقف والأهداف",
              ["السهم", "الإشارة", "الدخول المرجعي", "الوقف", "أقرب مقاومة", "هدف 2R", "هدف 3R", "بلوغ 2R / 3R تاريخياً", "خروج الخطة تحت", "خروج الاستراتيجية الأصلي", "فلتر الاستثمار"], rows))
    done = {r["s"] for r in fin}
    rest = [r for r in wait if r["s"] not in done]
    T.append(("الاستراتيجيات الست على من اجتاز القواعد 1 إلى 3", ["السهم", "الشرعية", *tf.SHORT.values()],
              [[who(r), "مكتملة" if r["sh"][0] else "غير مكتملة", *(tf.mark(n, sig, c) for n, _, sig, c in r["st"])]
               for r in sorted(wait, key=lambda r: not r["sh"][0])]))
    rows = []
    for r in rest:
        if r["sh"][0]:
            x = full[r["s"]]
            k, lv, stop = trigger(x)
            z = aims(lv, stop)
            brief.append([who(r), "انتظار مضاربة", N(r["c"]), f"إغلاق فوق {N(lv)}", N(stop), f"2R: {W(z['t2'], lv)}", f"3R: {W(z['t3'], lv)}",
                          "مشروط، وليس إشارة" + ("" if r["rules"][3][1] else ". حالة السوق تمنع الدخول")])
            rows.append([who(r), N(r["c"]), f"{tf.SHORT[k]}: إغلاق فوق {W(lv, r['c'])}", W(stop, lv), W(z["t2"], lv), W(z["t3"], lv),
                         f"{HIT[k][0]:.0%} / {HIT[k][1]:.0%}", N(r["s100"]), left(r["s"])])
    T.append(("قائمة الانتظار: خطة مشروطة وليست إشارة",
              ["السهم", "الإغلاق", "الدخول المشروط", "الوقف", "هدف 2R", "هدف 3R", "بلوغ 2R / 3R تاريخياً", "خروج الخطة تحت", "فلتر الاستثمار"], rows))
    bad = [who(r) for r in rest if not r["sh"][0]]
    notes = ["الأهداف في قائمة الانتظار محسوبة من مستوى الاختراق، ولا تعمل إلا إذا صارت حالة السوق مناسبة وبقيت القواعد الأخرى متحققة. "
             "المستويات تتغير كل جلسة" + ("، واختراق 20 يحتاج أيضاً حجماً 1.5 ضعف المعتاد." if any("اختراق 20" in x[2] for x in rows) else ".")] if rows else []
    if bad:
        notes.append("في الانتظار دون اكتمال الشرعية، فلا تُعرض لها أهداف: " + "، ".join(bad) + ".")
    if loose:
        notes.append("إشارات لم تكتمل شروطها: " + "؛ ".join(f"{who(r)} (ينقصه {'، '.join(r['miss']) or 'الشرعية'})" for r in loose[:8])
                     + (f"؛ و{len(loose) - 8} غيرها" if len(loose) > 8 else "") + ".")
    return T, notes + [TARGET_NOTE], brief


# ---------- الاستثمار ----------
def slow(x):
    """بنود النمو الراسبة من تقديرات 2027. الناقص لا يُعد راسباً."""
    return [n for n, v, h in (("نمو الربح", x["g"], .05), ("نمو الإيراد", x["rev"], .03)) if v is not None and v < h - 1e-9]


NO_FC = {"eps": None, "g": None, "rev": None, "src": None, "tgt": None}


def forecast(sym):
    """المنشور علناً في صفحة التوقعات: ربح السهم والإيراد للسنتين، ومتوسط هدف المحللين وعددهم."""
    rows, raw = tf.page(f"{tf.SOURCE}{sym}/forecast/")
    return read_forecast(rows, re.sub(r"\s+", " ", html.unescape(re.sub(r"<!--.*?-->|<[^>]+>", " ", raw, flags=re.S))))


def read_forecast(rows, text):
    head = next((r for r in rows if r[0] == "Fiscal Year"), [])
    ends = next((r for r in rows if r[0] == "Period Ending"), [])
    out = {"eps": None, "g": None, "rev": None, "src": None, "tgt": None}
    m = re.search(r"According to (\d+) analysts?\b.{0,160}?average price target of SAR ([\d,]+\.?\d*)", text)
    if m:
        out["tgt"] = (float(m[2].replace(",", "")), int(m[1]))
    i = next((i for i, h in enumerate(head) if re.fullmatch(r"FY \d{4}E", h)), None)
    end = re.search(r"([A-Z][a-z]{2} \d{1,2}, \d{4})$", ends[i]) if i and i < len(ends) else None
    if not end:
        return out
    end = dt.datetime.strptime(end[1], "%b %d, %Y").date()

    def pair(name, when):
        x = re.search(rf"{name} {when} Year (-?[\d,.]+[KMBT]?)(?: from (-?[\d,.]+[KMBT]?))?", text)
        return (tf.num(x[1]), tf.num(x[2])) if x else (None, None)
    (e1, e0), (e2, _), (r1, r0), (r2, _) = pair("EPS", "This"), pair("EPS", "Next"), pair("Revenue", "This"), pair("Revenue", "Next")
    grow = lambda a, b: a / b - 1 if a is not None and b and b > 0 else None
    if end.month == 12 and end.year in (YEAR, YEAR - 1):
        now = end.year == YEAR
        out["eps"], out["g"], out["rev"] = (e1, grow(e1, e0), grow(r1, r0)) if now else (e2, grow(e2, e1), grow(r2, r1))
        out["src"] = "StockAnalysis"
    elif end.month < 12 and end.year == YEAR and None not in (e1, e2):  # سنة مالية تنتهي قبل ديسمبر: تُحوّل إلى ميلادية
        out["eps"], out["src"] = (e1 * end.month + e2 * (12 - end.month)) / 12, "StockAnalysis، محوّل إلى سنة ميلادية"
    if out["eps"] is None:
        out["src"] = None
    return out


def targets(c, fy, eps, sah):
    """أسعار القسم 3 في فلتر تاسي 4.2. None إن نقص رقم أساسي، فلا يُعرض سعر دخول ناقص الدليل."""
    if not sah["ok"] or fy is None or fy <= 0 or eps is None or eps <= 0:
        return None
    hi, lo = max(sah["cur"], sah["avg"]), min(sah["cur"], sah["avg"])
    by_eps, by_cash = eps / (hi + PREMIUM) * 100, c * fy / hi
    cap = min(by_eps, by_cash)
    return {"by_eps": by_eps, "by_cash": by_cash, "cap": cap, "buy": cap * .9, "bind": "النقد" if by_cash < by_eps else "الربح",
            "fair": eps / (sah["cur"] + PREMIUM) * 100, "best": eps / (lo + PREMIUM) * 100, "sell": eps / (sah["cur"] + 1) * 100,
            "yld": eps / c * 100, "req": hi + PREMIUM}


def price_block(r, sah, known, fc, today):
    """(الأسعار، مصدر التقدير، ملاحظة اختلاف). السجل اليدوي الحديث مقدم لأنه مر على اختبار الواقعية."""
    k = known.get(r["s"])
    fresh = k and 0 <= (today - dt.date.fromisoformat(k["date"])).days <= tf.VERIFIED_DAYS
    eps, src, diff = (float(k["eps27"]), f"فحص {k['date']}", None) if fresh else (fc["eps"], fc["src"], None)
    if fresh and fc["eps"] and abs(fc["eps"] / eps - 1) > .05:
        diff = f"{who(r)}: المعتمد {eps:g} والمصدر {fc['eps']:g}"
    return targets(r["c"], r["fy"], eps, sah), eps, src, diff, k if fresh else None


def invest_tables(f, fin, near, sah, known, fc, today, trading):
    T = [("فلتر الاستثمار: كم بقي بعد كل مرحلة", ["المرحلة", "القاعدة", "بقي", "خرج"], [[a, b, str(n), str(len(o))] for a, b, n, o in f.stages])]
    A, B, C, diffs, skip, blank, brief, cashy, gone = [], [], [], [], [], [], [], [], []
    for r in fin:
        z, eps, src, diff, k = price_block(r, sah, known, fc[r["s"]], today)
        x, c = fc[r["s"]], r["c"]
        diffs += [diff] if diff else []
        tgt = f"{W(x['tgt'][0], c)}، {x['tgt'][1]} محلل" if x["tgt"] else "–"
        A.append([who(r), N(c), *((W(z["buy"], c), f"{W(z['cap'], c)}، حد {z['bind']}", f"{N(z['fair'])} / {N(z['best'])}", W(z["sell"], c),
                                   f"{z['yld']:.1f}% / {z['req']:.1f}%") if z else ("–",) * 5), tgt, f"{eps:g} ({src})" if eps else "غير متاح"])
        weak = slow(x)
        where = "لا سعر دخول، ينقص تقدير أو رقم" if not z else "السعر ضمن الشراء المستهدف" if c <= z["buy"] else \
            "انتظر سعر الشراء المستهدف" if c <= z["cap"] else "أعلى من أقصى دخول"
        if weak:
            act = f"لا شراء: {'، '.join(weak)} أقل من حد الفلتر"
        elif k and k["class"] == "جاهز":
            act = where + ". راجع آخر النتائج والأخبار قبل أي قرار"
        elif k:
            act = f"لا شراء قبل حسم: {k['blocker']}. {where}"
        else:
            act = f"أكمل الفحص اليدوي في tasi-filter أولاً. {where}"
        brief.append([who(r), "استثمار", N(c), *((f"شراء {N(z['buy'])}، وأقصى دخول {N(z['cap'])}", "بلا وقف، مراجعة كل ربع", f"سعر عادل: {W(z['fair'], c)}",
                                                  f"مراجعة البيع: {W(z['sell'], c)}") if z else ("–",) * 4), f"{k['class']} ({k['date']})" if k else "ينقصه الفحص اليدوي"])
        if z and z["bind"] == "النقد":
            cashy.append(f"{who(r)} (النقد لا يدعم سعراً فوق {N(z['cap'])})")
        B.append([who(r), f"{k['class']} ({k['date']})" if k else "اجتاز الأرقام، ولم يُفحص كاملاً", f"{r['roic']:.0f}%", f"{r['fcf3']:.0%}", f"{r['fy']:.1f}%",
                  f"{P(x['g'], 0)} / {P(x['rev'], 0)}", "، ".join(r["warn"]) or "لا يوجد", "نعم" if r["s"] in trading else "لا", act])
    for r in near:
        if not r["sh"][0]:
            skip.append(who(r))
            continue
        if x := tf.excluded(r["s"], known, today):
            gone.append(f"{who(r)}: {x}")
            continue
        z, eps, src, diff, k = price_block(r, sah, known, fc[r["s"]], today)
        diffs += [diff] if diff else []
        if not z:
            blank.append(f"{who(r)} ({'، '.join(r['why']) or 'رقم ناقص'})")
            continue
        C.append((z["cap"] / r["c"], [who(r), N(r["c"]), W(z["cap"], r["c"]), W(z["buy"], r["c"]), N(z["sell"]), f"{z['yld']:.1f}% / {z['req']:.1f}%",
                                      "، ".join(r["why"] + [f"{w} 2027 أقل من حد الفلتر" for w in slow(fc[r["s"]])]) or "–", f"{k['class']} ({k['date']})" if k else "–"]))
    T += [("مرشحو الاستثمار: أسعار الشراء والأهداف", ["السهم", "السعر", "الشراء المستهدف", "أقصى دخول", "السعر العادل أساسي / متفائل", "مراجعة البيع", "العائد / المطلوب",
                                                      "متوسط هدف المحللين", f"ربح السهم المتوقع {YEAR}"], A),
          ("مرشحو الاستثمار: الجودة والقرار", ["السهم", "التصنيف", "ROIC", "نقد 3 سنوات", "عائد النقد بعد الفوائد", "نمو الربح / الإيراد المتوقع", "تحذيرات", "في قوائم المضاربة", "ماذا تفعل"], B),
          ("متابعة استثمارية: شركات اجتازت الجودة ويمنعها السعر أو النمو", ["السهم", "السعر", "أقصى دخول", "الشراء المستهدف", "مراجعة البيع", "العائد / المطلوب", "المانع في التصفية", "آخر فحص كامل"],
           [x for _, x in sorted(C, key=lambda q: -q[0])])]
    notes = [f"«صح» {sah['cur']:.2f}% لشهر {sah['month']} ومتوسط 6 أشهر {sah['avg']:.2f}%."
             + ("" if sah["ok"] else " العائد قديم، فتوقفت مراحل السعر ولم تُحسب أسعار الدخول. حدّث assets/sah.json.")]
    paid = [f"{who(r)} ({r['int']:,.0f} مليون)" for r in fin + near if r["sh"][0] and (r.get("int") or 0) >= .5]
    if paid:
        notes.append("خُصمت من النقد فوائد مدفوعة في آخر 12 شهراً سجلتها الشركة خارج التشغيل: " + "، ".join(paid) + ".")
    if cashy:
        notes.append("السعر العادل ومراجعة البيع محسوبان من الربح وحده، فاقرأهما بحذر في: " + "، ".join(cashy) + ".")
    if diffs:
        notes.append("تقدير ربح مختلف بين الفحص الكامل والمصدر، والمعتمد هو الفحص: " + "؛ ".join(diffs) + ".")
    if skip:
        notes.append("اجتازت الجودة والنقد دون اكتمال الشرعية، فلا تُعرض لها أسعار: " + "، ".join(skip) + ".")
    if gone:
        notes.append("مستبعدة في آخر فحص كامل، فلا تُعرض لها أسعار: " + "؛ ".join(gone) + ".")
    if blank:
        notes.append("اجتازت الجودة والنقد ولا تكفي بياناتها لحساب سعر دخول: " + "؛ ".join(blank) + ".")
    return T, notes + ["مرشح الاستثمار ليس «جاهزاً» قبل فحص الأطراف ذات العلاقة ورأي المراجع والضريبة التكميلية والبنود غير المتكررة بمهارة tasi-filter. "
                       "«مراجعة البيع» سعر إعادة تقييم، والسعر العادل ناتج معادلة، وهدف المحللين رأيهم. لا شيء منها توقع مضمون."], brief


def zone_table(fin, wait, full, acc, ifin, near, sah, known, fc, today):
    """صفوف «أفضل مناطق الشراء والبيع» لكل المسارات. لا صف لسهم لم تكتمل شرعيته أو استُبعد. الاستثمار أقرب 5 إلى أسعارها."""
    out, done = [], {r["s"] for r in fin}
    for r in fin + [r for r in wait if r["s"] not in done]:
        z = cs.zone(full[r["s"]], r["sh"][0])
        if z and not zones.far(z):
            out.append(zones.row(who(r), "مضاربة", z))
    for r in acc or []:
        if r["sh"][0] and r["stage"] != "recent":
            z = zones.trade(r["c"], r["entry"], r["stop"], None, r["stage"] == "break", "" if r["stage"] == "break" else f"{r['label']}، وتحتاج حجم {r['vol']:,.0f}", r["max"])
            if z:
                out.append(zones.row(who(r), "تجميع", z))
    inv = []
    for r in ifin + near:
        if not r["sh"][0] or tf.excluded(r["s"], known, today) or slow(fc.get(r["s"]) or NO_FC):   # ضعف النمو استبعاد وليس مسألة سعر
            continue
        z, _, _, _, k = price_block(r, sah, known, fc.get(r["s"]) or NO_FC, today)
        passed = r in ifin
        if not z or not passed and z["cap"] and z["cap"] / r["c"] < .7:      # يحتاج هبوطاً فوق 30%، فليس مرشحاً قريباً
            continue
        ready = bool(passed and k and k["class"] == "جاهز")
        v = zones.invest(r["c"], z["buy"], z["cap"], z["sell"], z["fair"], z["bind"] == "النقد", ready, "" if ready or passed else "يمنعها السعر")
        if v:
            inv.append((not passed, -z["cap"] / r["c"], zones.row(who(r), "استثمار", v)))
    return out + [x for *_, x in sorted(inv, key=lambda q: q[:2])[:5]]


def forecasts(rows, near):
    """تقديرات الأسهم المكتملة شرعياً. رفض المصدر يترك التقدير المحفوظ الحديث وحده."""
    try:
        fc = {s: {**NO_FC, **x} for s, x in tf.many(forecast, [r["s"] for r in rows]).items()}
    except tf.Blocked:
        fc = {r["s"]: NO_FC for r in rows}
    for r in near:
        fc.setdefault(r["s"], NO_FC)
    return fc


def exits(f, fin):
    """أين خرج السهم من مسار الاستثمار، بكلمات قصيرة."""
    if not f:
        return lambda s: "لم يعمل المسار"
    out = {s: f"خرج عند {name}" + (f": {why}" if name != "غير مالية" and why else "") for name, _, _, o in f.stages for s, _, why in o}
    names = {r["s"] for r in fin}
    return lambda s: "مرشح للتحقق" if s in names else out.get(s, "–").replace("خرج عند غير مالية", "قطاع مالي، خارج الفلتر")


# ---------- العرض ----------
def show(T):
    for title, h, rows in T:
        print(f"\n## {title}")
        print("| " + " | ".join(h) + " |\n" + "|---" * len(h) + "|\n" + "\n".join("| " + " | ".join(r) + " |" for r in rows) if rows
              else "لا يوجد. القائمة الفارغة نتيجة صحيحة.")


CSS = """:root{color-scheme:light dark;--bg:#f9f9f9;--sf:#fff;--tx:#191919;--t2:#5f5f5f;--gr:#e7e7e7;--ax:#b5b5b5;--a:#257de0;--neg:#dc3c3d;--up:#17703a;--dn:#b3261e}
@media(prefers-color-scheme:dark){:root{--bg:#0b0b0b;--sf:#191919;--tx:#efefef;--t2:#a5a5a5;--gr:#303030;--ax:#5a5a5a;--a:#338ced;--up:#5fcf86;--dn:#ff8a80}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:16px/1.7 "Noto Sans Arabic","Segoe UI",Tahoma,sans-serif}main{max-width:1120px;margin:auto;padding:28px 16px}
h1{font-size:26px;line-height:1.4;margin:0}h2{font-size:21px;margin:44px 0 0}h3{font-size:16px;margin:24px 0 8px}.sub{color:var(--t2);font-size:14px;margin:8px 0}.op{font-size:20px;font-weight:700;line-height:1.6;margin:14px 0 20px}
.card{background:var(--sf);border:1px solid var(--gr);border-radius:8px;padding:8px 14px;overflow-x:auto}.card.pad{padding:16px;margin-bottom:12px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(165px,1fr));gap:12px}.tile{background:var(--sf);border:1px solid var(--gr);border-radius:8px;padding:12px 16px}.tile span{display:block;color:var(--t2);font-size:13px}.tile b{font-size:24px;margin-inline-end:8px}
.meter{position:relative;height:14px;border-radius:7px;background:var(--gr);margin:34px 0 30px}.meter b{position:absolute;inset-block:0;right:0;border-radius:7px;background:var(--a)}.meter i{position:absolute;top:-5px;bottom:-5px;width:2px;background:var(--tx);right:50%}
.meter span{position:absolute;font-size:13px;white-space:nowrap}.meter .v{bottom:20px}.meter .t{top:20px;right:50%;transform:translateX(50%);color:var(--t2)}
.bars{display:grid;grid-template-columns:minmax(120px,auto) 1fr;gap:8px 14px;font-size:14px;align-items:center;margin-bottom:12px}.bt{position:relative;height:20px;direction:ltr}.bt *{position:absolute}.bt i{left:50%;top:-4px;bottom:-4px;width:1px;background:var(--ax)}
.bt b{top:3px;height:14px;width:calc(var(--w)*var(--k,1))}.bt b.pos{left:50%;background:var(--a);border-radius:0 4px 4px 0}.bt b.neg{right:50%;background:var(--neg);border-radius:4px 0 0 4px}.bt span{line-height:20px;font-variant-numeric:tabular-nums}.bt span.pos{left:calc(50% + var(--w)*var(--k,1) + 6px)}.bt span.neg{right:calc(50% + var(--w)*var(--k,1) + 6px)}
table{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums}th,td{padding:8px;text-align:right;vertical-align:top;border-bottom:1px solid var(--gr);min-width:74px}tr:last-child td{border-bottom:0}th{color:var(--t2);font-weight:500}td.long{min-width:210px}td.mid{min-width:118px}bdi{white-space:nowrap}
th:first-child,td:first-child{position:sticky;right:0;background:var(--sf);z-index:1;min-width:104px;font-weight:600}.up{color:var(--up)}.dn{color:var(--dn)}
@media(max-width:600px){.brief tr:first-child{display:none}.brief table,.brief tbody,.brief tr{display:block}.brief tr{padding:10px 0;border-bottom:1px solid var(--gr)}.brief tr:last-child{border:0}.brief td{display:flex;justify-content:space-between;gap:16px;border:0;padding:3px 0;min-width:0!important;font-size:14px}.brief td::before{content:attr(data-l);color:var(--t2);flex:none}.brief td:first-child{font-size:16px}.brief td:first-child::before,.brief .nil{content:none}.brief .nil{display:none}
.tiles{grid-template-columns:1fr 1fr}.tile{padding:10px 12px}.tile b{font-size:20px;display:block}.bars{grid-template-columns:118px 1fr;font-size:13px;gap:8px}.bt{--k:.5}}"""


def rtl(x):
    """نص عربي آمن للصفحة. الأرقام والتواريخ والرموز اللاتينية تُعزل حتى لا ينعكس ترتيبها."""
    return re.sub(r"S&amp;P 500|RSI\(2\)|\d+(?:\.\d+)?[Rx]\b|\d{4}-\d{2}(?:-\d{2})?(?: \d{2}:\d{2})?|[+−-]?\d+(?:[.,]\d+)*%?", lambda k: f'<bdi dir="ltr">{k[0]}</bdi>', html.escape(x, quote=False))


def page(day, head, m, sec, parts):
    e = rtl

    def cell(c, label):
        cls = "up" if re.fullmatch(r"\+[\d.]+%", c) and c.strip("+0.%") else "dn" if re.fullmatch(r"−[\d.]+%", c) and c.strip("−0.%") else "long" if len(c) > 34 else "mid" if len(c) > 13 else "nil" if c == "–" else ""
        return f'<td data-l="{html.escape(label)}"' + (f' class="{cls}"' if cls else "") + f"><span>{e(c)}</span></td>"
    table = lambda h, rows: '<div class="card">' + ("<table><tr>" + "".join(f"<th>{e(x)}</th>" for x in h) + "</tr>" + "".join(
        "<tr>" + "".join(map(cell, r, h)) + "</tr>" for r in rows) + "</table>" if rows else '<p class="sub">لا يوجد. القائمة الفارغة نتيجة صحيحة.</p>') + "</div>"
    tone = lambda c: "up" if c[:1] == "+" else "dn" if c[:1] == "−" else "sub"
    first = dict((t, rows) for t, _, rows in parts[1][1]).get("المؤشر والمؤثرات", [])
    tiles = "".join(f'<div class="tile"><span>{e(r[0])}</span><b>{e(r[1])}</b><bdi dir="ltr" class="{tone(r[2])}">{r[2]}</bdi></div>' for r in first)
    up = m["up"] * 100
    meter = (f'<div class="card pad"><div class="sub">الأسهم السائلة فوق متوسط 200 يوم</div><div class="meter"><b style="width:{up:.1f}%"></b><i></i>'
             f'<span class="v" style="right:0"><strong>{up:.0f}%</strong> الآن</span><span class="t">الحد المطلوب: أكثر من {cs.BREADTH:.0%}</span></div></div>')
    top = max([abs(p) for _, p in sec] + [.001])
    bars = "".join(f'<div>{e(g)}</div><div class="bt" title="{html.escape(g)} {P(p, 2)}"><i></i><b class="{(k := "neg" if p < 0 else "pos")}" style="--w:{abs(p) / top * 34:.1f}%"></b>'
                   f'<span class="{k}" style="--w:{abs(p) / top * 34:.1f}%">{P(p, 2)}</span></div>' for g, p in sec)
    body = ""
    for title, T, notes in parts:
        body += f"<h2>{e(title)}</h2>"
        for t, h, rows in T:
            body += f"<h3>{e(t)}</h3>" + (meter if t == "اتساع السوق" else f'<div class="card pad bars">{bars}</div>' if t.startswith("القطاعات") else "") + (f'<div class="brief">{table(h, rows)}</div>' if title == "الخلاصة" else table(h, rows))
        body += "".join(f'<p class="sub">{e(x)}</p>' for x in notes)
    return (f'<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ملخص السوق السعودي {day}</title>'
            f'<style>{CSS}</style></head><body><main><h1>ملخص السوق السعودي، جلسة {e(day)}</h1><div class="op">{e(head)}</div><div class="tiles">{tiles}</div>{body}'
            '<p class="sub">المصادر: Yahoo Finance للأسعار، وStockAnalysis للقوائم والتقديرات، وأرقام للقوائم الشرعية. تحليل تعليمي وليس توصية مرخصة.</p></main></body></html>')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--html", help="حفظ الصفحة")
    p.add_argument("--today", action="store_true", help="للتشغيل المجدول: اليوم جلسة وإغلاقها وصل، وإلا توقف")
    p.add_argument("--sah", default=os.path.join(tf.ASSETS, "sah.json"))
    p.add_argument("--shariah", default=os.path.join(tf.ASSETS, "shariah.csv"))
    p.add_argument("--verified", default=os.path.join(tf.ASSETS, "verified.csv"))
    a = p.parse_args()
    sah, ix, now = tf.load_sah(a.sah), tasi(), dt.datetime.now(RIYADH)
    if a.today and (stop := gate_day(ix, now)):
        print(stop[1])
        sys.exit(stop[0])
    res, m, book, live = tf.collect(a.shariah)
    if not m:
        print("وصلت أسعار أقل من 80% من الشركات، فلا ملخص. أعد المحاولة لاحقاً.")
        sys.exit(3)
    if a.today and m["d"] != str(now.date()):
        print(f"إغلاق اليوم لم يصل بعد من المصدر، والمتاح {m['d']}.")
        sys.exit(3)
    today, full = dt.date.fromisoformat(m["d"]), {r["s"]: r for r in res}
    M, head, sec, n1 = market_tables(res, m, ix)
    if ix and str(ix["at"].date()) > m["d"]:
        n1.insert(0, f"جلسة {ix['at'].date()} غير مكتملة، فكل الجداول على إغلاق {m['d']} عدا سطر تاسي.")
    print(f"# ملخص السوق السعودي، جلسة {m['d']}\n**{head}**")
    show(M)
    print("\n" + "\n".join("- " + x for x in n1), flush=True)  # السوق أولاً، ثم التصفية
    n2 = [f"القوائم الشرعية ({'مباشرة' if live else 'نسخة محفوظة'}): {next((r.get('date') for r in book.values()), 'غير متاحة')}. قائمة الإنماء ليست في المصدر."]
    f, fin, wait, loose = tf.trade_track(res, m, book)
    known = tf.load_csv(a.verified)
    try:
        g, ifin, near = tf.invest_track(res, sah, book, known, today)
    except tf.Blocked as x:
        g, ifin, near, err = None, [], [], f"مصدر القوائم رفض الاتصال أو لم يكتمل ({x})"
    T2, n, b1 = trade_tables(f, fin, wait, loose, full, exits(g, ifin))
    n2 += n
    if g:
        rows = ifin + [r for r in near if r["sh"][0]]
        fc = forecasts(rows, near)
        trading = {r["s"] for r in fin + wait}
        T3, n3, b2 = invest_tables(g, ifin, near, sah, known, fc, today, trading)
        both = [who(r) for r in ifin if r["s"] in trading]
        n3.insert(1, "مرشح للاستثمار وموجود في قوائم المضاربة: " + ("، ".join(both) or "لا يوجد، وهذا معتاد لأن الفلتر يبحث عن الرخيص والقواعد عن القوي") + ".")
    else:
        b2 = [["لم يعمل هذا المسار", "استثمار", "–", "–", "–", "–", "–", "عطل في المصدر وليس نتيجة"]]
        T3, n3 = [("مرشحو الاستثمار: أسعار الشراء والأهداف", ["الحالة", "السبب"], [["لم يعمل هذا المسار", err]])], ["هذا عطل في المصدر وليس نتيجة، ولا يعني غياب المرشحين. أعد المحاولة لاحقاً."]
    if not fin:
        b1.insert(0, ["لا مرشح اليوم", "مضاربة ورقية", "–", "–", "–", "–", "–", "توقفت التصفية عند «" + next(x[0] for x in f.stages if not x[2]) + "»"])
    if g and not sah["ok"]:
        b2 = [["لم تُحسب الأسعار", "استثمار", "–", "–", "–", "–", "–", f"عائد «صح» قديم ({sah['month']})، وهذا ليس غياباً للمرشحين"]]
    elif g and not ifin:
        b2 = [["لا مرشح اليوم", "استثمار", "–", "–", "–", "–", "–", "توقفت التصفية عند «" + next(x[0] for x in g.stages if not x[2]) + "»"]]
    brief = [("المرشحون والأهداف في جدول واحد", ["السهم", "المسار", "السعر", "الدخول أو الشراء", "الوقف", "الهدف الأول", "الهدف الثاني", "الحالة"], b1[:9] + b2)]
    zt = zone_table(fin, wait, full, None, ifin, near, sah, known, fc if g else {}, today)
    brief.append(("أفضل مناطق الشراء والبيع", zones.HEAD, zt))
    parts = [("السوق", M, n1), ("المضاربة: القواعد الأربعة والاستراتيجيات الست", T2, n2), ("الاستثمار: فلتر تاسي", T3, n3)]
    for title, T, notes in parts[1:]:
        print(f"\n# {title}")
        show(T)
        print("\n" + "\n".join("- " + x for x in notes))
    print("\n# الخلاصة")
    show(brief)
    if zt:
        print("\n" + "\n".join("- " + x for x in zones.notes(True)))
    print("\nالمضاربة ورقية فقط. تحليل تعليمي وليس توصية مرخصة.")
    if a.html:
        with open(a.html, "w", encoding="utf-8") as fh:
            fh.write(page(m["d"], head, m, sec, [("الخلاصة", brief, zones.notes(True) if zt else []), *parts]))
        print(f"الصفحة: {a.html}")


if __name__ == "__main__":
    main()
