#!/usr/bin/env python3
"""المضارب الأمريكي: حالة السوق، مسح الأسهم، فحص سهم مع خطة صفقة، وربطه بنتيجة us-filter.

  us_trader.py market                                   حالة السوق والقطاعات والمواعيد المؤثرة
  us_trader.py scan --html scan.html                    من تحققت فيه إشارة مع الشروط، وقائمة الانتظار
  us_trader.py check ADBE --capital 20000 [--sah ... --sah-month 2026-12]   فحص كامل وخطة وكمية
  us_trader.py quote ADBE NVDA                          آخر سعر بوقته، مع ما قبل الافتتاح وما بعد الإغلاق
  us_trader.py size --entry 100 --stop 94 --capital 20000
  us_trader.py universe                                 تحديث قائمة S&P 500

الحساب على آخر إغلاق مكتمل. الشراء فقط ومن مال المستخدم، بلا هامش ولا بيع على المكشوف ولا خيارات.
"""
import argparse
import collections
import datetime as dt
import glob
import html
import importlib.util
import json
import math
import os
import re
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import trade_tool as tt  # noqa: E402
import us_data as ud  # noqa: E402

MIN_VALUE = 20e6                                # حد السيولة نفسه في us-filter
BREADTH, TOP = 0.50, 200 / 3                    # حدود «الشروط الأربعة» في تاسي كما هي، دون ضبط على السوق الأمريكي
EARN_BLOCK = 5                                  # جلسات قبل النتائج يُمنع فيها الدخول (اجتهادي)
KEYS = [k for k in tt.STRATS if k != "trend200"]  # متابعة الاتجاه حالة مستمرة وليست إشارة دخول
GATES = ("حالة السوق: أكثر من نصف الأسهم فوق متوسط 200", "قوة السهم: من أقوى ثلث في السوق خلال سنة",
         "هدوء السهم: ليس من أكثر ثلث الأسهم تذبذباً", "الاتجاه: الإغلاق فوق متوسط 100")
FEE, SLIP, SAR = 0.15, 0.05, 3.75
CACHE = os.path.join(tempfile.gettempdir(), "us_trader")
NAMES = {k: v[0].replace("، هدف 2R", "") for k, v in tt.STRATS.items()}   # الخروج هنا بمتوسط 100 لا بهدف ثابت
f2 = lambda x: "غير متاح" if x is None else f"{x:,.2f}"


def plan_rules():
    """قواعد الخطة نفسها التي تُعطى للمستخدم: الدخول فوق متوسط 100، والخروج عند أول إغلاق تحته أو عند الوقف، بلا هدف ثابت.
    الشروط الثلاثة الأخرى تحتاج السوق كله في كل يوم، فلا تدخل في اختبار سهم وحده."""
    def gated(entry):
        return lambda b, t, i: entry(b, t, i) if t["s100"][i] is not None and b["c"][i] > t["s100"][i] else None
    out = lambda b, t, i, held: t["s100"][i] is not None and b["c"][i] < t["s100"][i]
    return {k: v if k == "trend200" else (NAMES[k], gated(v[1]), out, None) for k, v in tt.STRATS.items()}


# ---------- الحساب ----------
def bars(rows):
    c = list(zip(*rows))
    return {"d": list(c[0]), "o": list(c[1]), "h": list(c[2]), "l": list(c[3]), "c": list(c[4]), "v": list(c[5]), "ohlc": True}


def snap(b, t):
    """ما تحتاجه الشروط الأربعة والقطاعات من سهم واحد عند آخر إغلاق."""
    c, v, i = b["c"], b["v"], len(b["c"]) - 1
    val = [x * y for x, y in zip(c[-63:], v[-63:]) if y > 0]
    up = [None if t["s200"][j] is None else c[j] > t["s200"][j] for j in (i, i - 1)]
    return {"d": str(b["d"][i]), "c": c[i], "p": c[i] / c[i - 1] - 1, "val": sum(val) / len(val) if val else 0, "up": up[0], "up1": up[1],
            "mom": c[i - 21] / c[i - 252] - 1 if i >= 252 else None, "m3": c[i] / c[i - 63] - 1 if i >= 63 else None,
            "vol": t["atr"][i] / c[i] if t["atr"][i] else None, "s100": tt.sma(c, 100)[i]}


def extra(b, t):
    """ما يحتاجه ملخص الجلسة: قمة وقاع سنة، والحجم مقابل متوسطه، وتغير أسبوع، وارتداد الدعم."""
    c, i = b["c"], len(b["c"]) - 1
    full = i >= 252
    return {"hi": full and b["h"][i] >= max(b["h"][-252:]), "lo": full and b["l"][i] <= min(b["l"][-252:]), "rv": t["rvol"][i],
            "w": c[i] / c[i - 5] - 1, "sup": support(b, t, i), "res": min((p for p, _ in tt.levels(b, t["atr"][i]) if p > c[i]), default=None) if t["atr"][i] else None,
            "exit": {"turtle": t["ll20"][i], "breakout": t["ll10"][i], "rsi2": t["s5"][i], "squeeze": t["s20"][i]}}


def light(job):
    """سهم واحد للمسح: اللقطة والإشارات وآخر 120 إغلاقاً. الفشل يُسجل ولا يوقف المسح."""
    s, name, sector, csv_dir = job
    base = {"s": s, "n": name, "g": sector}
    try:
        rows = ud.daily(s, dt.date.today() - dt.timedelta(days=900), csv_dir)
        if len(rows) < 60:
            return {**base, "err": f"تاريخ قصير ({len(rows)} يوماً)"}
        b = bars(rows)
        t = tt.indicators(b)
        return {**base, "filled": s in ud.FILLED, "q": snap(b, t), "sig": tt.signals(b, t, len(b["c"]) - 1), "x": extra(b, t), "px": [round(x, 2) for x in b["c"][-120:]]}
    except (ud.SourceError, ValueError, ZeroDivisionError) as e:
        return {**base, "err": str(e)}


def support(b, t, i, wing=5, near=0.015):
    """ارتداد من دعم أفقي: وقف مبدئي إن تحقق، وإلا None. التعريف مثبت قبل اختباره، فلا يُضبط.
    الدعم قاع متأرجح خلال سنة (أدنى من 5 جلسات قبله وبعده) لمسه قاع آخر ضمن 1.5%. والارتداد: أدنى اليوم وصل إليه،
    والإغلاق فوقه وفوق الافتتاح، وإغلاق أمس فوقه."""
    l, c, a = b["l"], b["c"], t["atr"][i]
    if i < 2 * wing or a is None or not c[i] > b["o"][i]:
        return None
    lows, j = [], i - wing                      # القاع يُعرف بعد 5 جلسات منه، فلا نظر إلى المستقبل
    while j >= wing and len(lows) < 12:
        if l[j] == min(l[j - wing:j + wing + 1]):
            lows.append((j, l[j]))
        j -= 1
    x = [v for j, v in lows if i - j <= 252]
    if any(l[i] <= v * 1.005 and c[i] > v and c[i - 1] > v and sum(abs(w / v - 1) < near for w in x) >= 2 for v in x):
        return c[i] - 2 * a


# نسبة الصفقات التي بلغت +2R قبل الوقف أو الخروج، 2006–2026، وتفصيلها في references/evidence.md
HIT_2R = {"turtle": .37, "breakout": .38, "pullback": .30, "rsi2": .30, "squeeze": .36}
EXITS = {"turtle": "إغلاق تحت أدنى 20 يوماً", "breakout": "إغلاق تحت أدنى 10 أيام", "rsi2": "إغلاق فوق متوسط 5", "squeeze": "إغلاق تحت متوسط 20"}


def aims(c, stop, key, x):
    """مستويات الصفقة عند سعر c: المخاطرة R، وهدفا 2R و3R، والمقاومة، وخروج الاستراتيجية الأصلي.
    للمتابعة وليست أوامر بيع: البيع عند 2R خفض متوسط الصفقة في الاختبار. key=None لارتداد الدعم، فلا نسبة له ولا خروج أصلي."""
    r = c - stop
    lv = (x.get("exit") or {}).get(key)
    old = f"{EXITS[key]} ({f2(lv)})" if key in EXITS else "هدف 2R نفسه" if key == "pullback" else "–"
    return {"stop": stop, "risk": r / c, "t2": c + 2 * r, "t3": c + 3 * r, "res": x.get("res"), "hit": HIT_2R.get(key), "old": old}


def percentile(xs, p):
    xs = sorted(xs)
    k = (len(xs) - 1) * p / 100
    j = int(k)
    return xs[j] + (k - j) * (xs[min(j + 1, len(xs) - 1)] - xs[j])


def market(res):
    """حدود المقارنة من الأسهم السائلة على آخر إغلاق. None إن نقصت البيانات عن 80% من القائمة، فالحكم على عينة ناقصة مضلل."""
    got = [r["q"] for r in res if "q" in r]
    if not got or len(got) < 0.8 * len(res):
        return None
    # آخر يوم وصل لمعظم الأسهم. سهم واحد سبق البقية بيوم لا يُسقط القراءة، ولا يُخلط يومان
    last, many = max(collections.Counter(q["d"] for q in got).items(), key=lambda z: (z[1], z[0]))
    if many < 0.8 * len(res):
        return None
    x = [q for q in got if q["d"] == last and q["val"] >= MIN_VALUE and q["up"] is not None and q["up1"] is not None]
    if len(x) < 40 or len(x) < 0.5 * len(res):
        return None
    return {"d": last, "n": len(x), "total": len(res), "up": sum(q["up"] for q in x) / len(x), "up1": sum(q["up1"] for q in x) / len(x),
            "mom": percentile([q["mom"] for q in x if q["mom"] is not None], TOP), "vol": percentile([q["vol"] for q in x if q["vol"]], TOP)}


def gates(q, m):
    mom, vol, s100 = q["mom"], q["vol"], q["s100"]
    return [(m["up"] > BREADTH, f"{m['up']:.0%} من الأسهم السائلة، والمطلوب أكثر من {BREADTH:.0%}"),
            (None, "يحتاج تاريخ سنة") if mom is None else (mom >= m["mom"], f"{mom:+.0%} دون آخر شهر، والحد {m['mom']:+.0%}"),
            (None, "غير متاح") if vol is None else (vol <= m["vol"], f"{vol:.1%} يومياً، والحد {m['vol']:.1%}"),
            (None, "يحتاج 100 يوم") if s100 is None else (q["c"] > s100, f"{f2(q['c'])} مقابل {f2(s100)}")]


def survey(csv_dir=None, fresh=False):
    """يمسح القائمة كلها، ويحفظ النتيجة حتى الإغلاق التالي كي لا تُعاد مئات الطلبات لكل سهم."""
    day = ud.last_session()
    path = os.path.join(CACHE, f"survey3_{day}.json")
    if not csv_dir and not fresh and os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    jobs = [(*x, csv_dir) for x in ud.universe()]
    with ProcessPoolExecutor(8) as ex:
        res = list(ex.map(light, jobs, chunksize=4))
    m = market(res)
    if m and m["d"] == str(day) and not csv_dir:   # لا يُحفظ مسح ناقص ولا مسح سبق تحديث المصدر
        os.makedirs(CACHE, exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False)
        os.replace(path + ".tmp", path)
    return res


def index_line(sym, name, csv_dir=None):
    try:
        c = [r[4] for r in ud.daily(sym, dt.date.today() - dt.timedelta(days=500), csv_dir)]
        if len(c) < 200:
            return None
        s = sum(c[-200:]) / 200
        return {"n": name, "c": c[-1], "p": c[-1] / c[-2] - 1, "gap": c[-1] / s - 1, "hi": c[-1] / max(c[-252:]) - 1}
    except ud.SourceError as e:
        print(f"تنبيه: تعذر {name} ({e})", file=sys.stderr)


# ---------- الربط مع us-filter ----------
HARD = ("النسب الشرعية", "الشرعية", "الدخل المحرم", "رأي المراجع", "الأطراف", "السيولة")


def find_filter():
    env = os.environ.get("US_FILTER_PATH")
    here = os.path.dirname(os.path.abspath(__file__))
    pats = [env] if env else []
    d = here
    for _ in range(6):                          # الإضافات المثبتة تكون في مجلدات متجاورة
        d = os.path.dirname(d)
        pats += [os.path.join(d, "us-filter", "scripts", "us_filter.py"), os.path.join(d, "us-filter", "skills", "us-filter", "scripts", "us_filter.py")]
    pats.append(os.path.expanduser("~/.claude/**/us-filter/scripts/us_filter.py"))
    return next((p for q in pats for p in glob.glob(q, recursive=True)), None)


FILTER_CACHE = os.path.join(tempfile.gettempdir(), "us_filter")


def load_filter():
    """وحدة us-filter نفسها، أو None إن لم تكن موجودة. القواعد تبقى في مهارتها ولا تُنسخ هنا."""
    path = find_filter()
    if not path:
        return None
    spec = importlib.util.spec_from_file_location("us_filter", path)
    uf = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(uf)
    os.makedirs(FILTER_CACHE, exist_ok=True)
    return uf


def fundamentals(sym, a, uf=None):
    """يشغّل us-filter على السهم ويعيد نتيجته. None مع السبب إن تعذر. uf وحدة محملة مسبقاً لعدة أسهم."""
    if not a.sah:
        return None, "لم يُمرر عائد «صح» (--sah و--sah-month)"
    uf = uf or load_filter()
    if not uf:
        return None, "مهارة us-filter غير موجودة في هذه البيئة"
    cache = FILTER_CACHE
    try:
        d = uf.load(sym, cache, a.year)
        if d["special_sector"]:
            return {"cls": "خارج الفلتر", "text": "بنك أو تأمين غالباً، وله معايير منفصلة", "hard": [], "soft": [], "prices": None, "earnings": d.get("earnings")}, None
        uf.load_quarters(d, cache)
    except (uf.Blocked, LookupError, TypeError, ValueError, ZeroDivisionError) as e:
        return None, f"تعذر us-filter: {e}"
    flag = {"ok": True, "no": False, None: None}
    d.update(shariah=flag[a.shariah], audit=flag[a.audit], related=flag[a.related])
    r = uf.evaluate(d, [float(x) for x in a.sah.split(",")])
    hard = [x for x in r["fails"] if x.startswith(HARD)]
    return {"cls": re.split("[:،]", r["result"])[0], "text": r["result"], "hard": hard, "soft": [x for x in r["fails"] if x not in hard],
            "prices": r["prices"], "earnings": d.get("earnings"), "warns": r["warns"], "over": [k for k, (v, lim) in (d.get("sh") or {}).items() if v >= lim] if d.get("sh") else None}, None


# ---------- الخطة ----------
def gap_stats(b, look=1260):
    """أسوأ فجوة افتتاح في آخر 5 سنوات. الوقف لا يحمي منها، فهي تحد الكمية."""
    o, c = b["o"][-look:], b["c"][-look:]
    g = sorted(o[i] / c[i - 1] - 1 for i in range(1, len(o)))
    return (g[0], sum(x < -0.05 for x in g)) if g else (0.0, 0)


def size(capital, entry, stop, risk=0.5, cap=20.0, worst=-0.10, gap_cap=2.0, fee=FEE, slip=SLIP, min_fee=0.0):
    """أصغر ثلاث كميات: المخاطرة عند الوقف، وسقف الصفقة، وسقف خسارة الفجوة."""
    k = (fee + slip) / 100
    loss1 = entry - stop + k * (entry + stop)
    room = max(0.0, capital * risk / 100 - 2 * min_fee)
    by = {"المخاطرة": math.floor(room / loss1), "سقف الصفقة": math.floor(capital * cap / 100 / (entry * (1 + k))),
          "الفجوة": math.floor(capital * gap_cap / 100 / (entry * max(-worst, 0.05)))}
    lim = min(by, key=by.get)
    q = by[lim]
    side = lambda v: max(min_fee, v * fee / 100) + v * slip / 100 if q else 0.0
    loss = q * (entry - stop) + side(q * entry) + side(q * stop)
    return {"q": q, "lim": lim, "value": q * entry, "loss": loss, "gap": q * entry * -worst,
            "cost": (side(q * entry) * 2) / (q * entry) if q else 0.0, "capital": capital}


def log_status(folder):
    """(هل اجتاز السجل الأمامي معياره للنسخة الحالية، وصف). بلا سجل فالطريقة غير مثبتة."""
    if not folder or not os.path.exists(os.path.join(folder, "days.csv")):
        return False, "السجل الأمامي لم يبدأ أو لم يُمرر مجلده، فالطريقة لم تثبت"
    import us_log                               # هنا لأن us_log يستورد هذا الملف
    ok_, closed = us_log.passed(folder, "1.0")
    return ok_, f"السجل الأمامي لم يثبت الطريقة بعد ({closed} صفقة مغلقة من {us_log.GOAL['trades']})"


def verdict(r, a):
    """الرأي وسببه. الترتيب مقصود: المانع القاطع أولاً، ثم نقص الشروط، ولا يُرفع الرأي إلى صفقة حقيقية بلا دليل وشرعية."""
    fu, g, sig = r["fund"], r["gate"], r["sig"]
    if fu and fu["hard"]:
        return "لا تدخل", "رسوب قاطع في us-filter: " + "، ".join(fu["hard"])
    if a.shariah == "no":
        return "لا تدخل", "السهم غير متوافق شرعياً حسب ما تحققت منه"
    if r["q"]["val"] < MIN_VALUE:
        return "لا تدخل", f"متوسط التداول {r['q']['val'] / 1e6:.1f} مليون دولار، والحد 20 مليوناً"
    if g is None:
        return "انتظار", "تعذر حساب حالة السوق، فلا يكتمل الحكم"
    miss = [GATES[j].split(":")[0] for j, (o, _) in enumerate(g) if not o]
    names = "، ".join(NAMES[k] for k in sig)
    if not sig:
        if not miss:
            return "قائمة انتظار", "الشروط الأربعة مكتملة، ولا توجد إشارة دخول عند هذا الإغلاق"
        if miss == ["حالة السوق"]:
            return "قائمة انتظار", "السهم قوي وهادئ وفي اتجاه صاعد، لكن حالة السوق لا تسمح"
        return "انتظار", "لا إشارة، ولم يتحقق: " + "، ".join(miss)
    if miss:
        return "انتظار", f"توجد إشارة ({names})، لكن لم يتحقق: {'، '.join(miss)}"
    e = r["earn"]
    if e["block"]:
        return "انتظار", f"نتائج الشركة في {e['date']}، خلال {EARN_BLOCK} جلسات. الفجوة بعدها قد تتجاوز الوقف"
    if not e["checked"]:
        return "صفقة ورقية", f"تحققت إشارة ({names}) مع الشروط، لكن موعد النتائج غير معروف"
    # اختبار سهم واحد لا يرفع الرأي: 22 «مدعومة» من 2,958 والحظ يعطي نحو 12. الذي يرفعه حكم السجل الأمامي على الطريقة كلها.
    # وهو يخفضه: سهم خسرت عليه قواعد الخطة نفسها لا يكون مرشحاً
    passed, note = r["log"]
    main = max(sig, key=sig.get)                # الاستراتيجية التي يأخذ منها قسم الخطة وقفه
    lost = bool(r["bt"]) and r["bt"]["res"]["all"][main]["avg"] <= 0
    if passed and r["bt"] and not lost and a.shariah == "ok" and fu and not fu["soft"]:
        return "مرشح لصفقة", f"إشارة ({names}) مع الشروط، والسجل الأمامي اجتاز معياره، ولا رسوب في us-filter"
    why = [] if passed else [note]
    if lost:
        why.append("قواعد الخطة خسرت على هذا السهم تاريخياً")
    elif not r["bt"]:
        why.append("تاريخ السهم أقصر من أن يُختبر")
    if a.shariah != "ok":
        why.append("الشرعية لم تُؤكد")
    if not fu:
        why.append("us-filter لم يُشغّل")
    elif fu["soft"]:
        why.append("راسب في: " + "، ".join(fu["soft"]))
    return "صفقة ورقية", f"تحققت إشارة ({names}) مع الشروط الأربعة، لكن {'، و'.join(why)}"


def pair(fund, sig_ok):
    """معنى اجتماع نتيجة الفلتر (قيمة) مع إشارة المضاربة (توقيت)."""
    if fund["hard"]:
        return "ممنوع استثماراً ومضاربة."
    if fund["cls"] in ("جاهز", "انتظار"):
        return ("القيمة والتوقيت متفقان: أقوى حالة. حدد مسبقاً هل هي استثمار أم مضاربة، ولكل منهما خروج مختلف." if sig_ok else
                "مناسب للاستثمار حسب الفلتر، ولا توقيت مضاربة الآن. السعر المستهدف في الفلتر هو المرجع وليس الشارت.")
    if fund["cls"] == "مراجعة":
        return "السعر أو الدورة يمنعان الاستثمار. إن دخلته مضاربةً فالخروج بقاعدة المضاربة فقط، ولا يتحول إلى استثمار عند الخسارة."
    if fund["cls"] == "استبعاد":
        return "راسب استثمارياً. المضاربة عليه ورقية فقط، ولا يُحتفظ به بعد كسر الوقف."
    return "الفلتر لم يكتمل. أكمل البنود الناقصة قبل أي مال حقيقي."


def study(sym, name, sector, a, m):
    rows = ud.daily(sym, dt.date(2010, 1, 1), a.csv_dir)
    if len(rows) < 260:
        raise ud.SourceError(f"تاريخ {sym} {len(rows)} يوماً، وأحتاج سنة على الأقل")
    b = bars(rows)
    t = tt.indicators(b)
    i = len(rows) - 1
    q = snap(b, t)
    r = {"s": sym, "n": name, "g": sector, "b": b, "t": t, "q": q, "sig": tt.signals(b, t, i), "gate": gates(q, m) if m else None,
         "stale": m is not None and q["d"] != m["d"], "gap": gap_stats(b), "bt": None, "lv": tt.levels(b, t["atr"][i])}
    if len(rows) >= 450:
        res = tt.backtest(b, (a.fee + a.slippage) / 100, list(tt.STRATS), rules=plan_rules())
        r["bt"] = {"res": res, "v": {k: tt.verdict(res["all"][k], res["a"][k], res["b"][k]) for k in tt.STRATS}}
    r["fund"], r["fund_err"] = fundamentals(sym, a)
    today = dt.datetime.now(ud.NY).date()
    if a.earnings:
        d, known, text = a.earnings, True, f"{a.earnings} (من المستخدم)"
    else:
        d, known, text = (None, False, "غير معروف") if a.csv_dir else ud.earnings(sym)
    near = d is not None and 0 <= ud.sessions_between(today, dt.date.fromisoformat(d)) <= EARN_BLOCK
    r["earn"] = {"date": d, "text": text, "checked": known, "block": near}
    r["log"] = log_status(a.log)
    r["op"], r["why"] = verdict(r, a)
    if r["stale"]:
        r["op"], r["why"] = "انتظار", (f"آخر سعر للسهم {q['d']} والسوق على {m['d']}. " + (
            "المصدر لم يكمل إغلاق بقية الأسهم، فأعد الفحص لاحقاً" if q["d"] > m["d"] else "قد يكون موقوفاً أو مستحوذاً عليه"))
    if r["sig"]:
        k = max(r["sig"], key=r["sig"].get)
        r["plan"] = {"k": k, "stop": r["sig"][k]}
        if a.capital:
            r["size"] = size(a.capital, q["c"], r["sig"][k], a.risk, a.max_position, r["gap"][0], fee=a.fee, slip=a.slippage, min_fee=a.min_fee)
    return r


# ---------- العرض ----------
def show_clock():
    k = ud.clock()
    print(f"الآن {k['ny']:%Y-%m-%d %H:%M} نيويورك، {k['ksa']:%H:%M} الرياض. السوق: {k['state']}. "
          f"الجلسة القادمة {k['open']:%Y-%m-%d} من {k['open']:%H:%M} إلى {k['close']:%H:%M} بتوقيت الرياض{' (إغلاق مبكر)' if k['early'] else ''}.")
    if not k["known"]:
        print("تنبيه: تقويم العطل في الأداة انتهى، فحدّثه من nyse.com.")
    ev = ud.macro()
    if ev:
        print("أحداث خلال 10 أيام: " + "، ".join(f"{d} {n}" for d, n in ev))


def filled_note(res):
    return (f"المصدر لم يملأ الإغلاق اليومي لعدد {sum(bool(r.get('filled')) for r in res)} سهماً، فأُخذ إغلاقها الرسمي من بيانات الساعة. "
            "حجمها هنا أقل من الرسمي، فقد تفوت إشارة تعتمد على الحجم.")


def show_market(m, res, idx):
    bad = [r for r in res if "err" in r]
    if not m:
        by = collections.Counter(r["q"]["d"] for r in res if "q" in r).most_common(3)
        print(f"تعذر حساب حالة السوق: المطلوب إغلاق اليوم نفسه لـ80% من {len(res)} سهماً، والواصل: "
              + ("، ".join(f"{n} على {d}" for d, n in by) or "لا شيء") + "."
              + (f" مثال: {bad[0]['err']}" if bad else ""))
        return
    print(f"# حالة السوق على إغلاق {m['d']}: {'مناسبة' if m['up'] > BREADTH else 'غير مناسبة'} للدخول\n"
          f"{m['up']:.0%} من {m['n']} سهماً سائلاً فوق متوسط 200 (الجلسة السابقة {m['up1']:.0%})، والمطلوب أكثر من {BREADTH:.0%}.")
    if m["d"] < str(ud.last_session()):
        print(f"⚠️ البيانات متأخرة: آخر جلسة مكتملة {ud.last_session()} ولم تصل بعد. لا تبنِ عليها صفقة.")
    if bad:
        print(f"لم تصل بيانات {len(bad)}: {'، '.join(r['s'] for r in bad[:10])}")
    if any(r.get("filled") for r in res):
        print(filled_note(res))
    rows = [x for x in idx if x]
    if rows:
        print("\n| المؤشر | الإغلاق | اليوم | عن متوسط 200 | عن قمة سنة |\n|---|---|---|---|---|")
        for x in rows:
            print(f"| {x['n']} | {x['c']:,.2f} | {x['p']:+.2%} | {x['gap']:+.1%} | {x['hi']:+.1%} |")


def sectors(res, m):
    out = {}
    for r in res:
        if "q" in r and r["q"]["d"] == m["d"] and r["q"]["m3"] is not None and r["q"]["up"] is not None:
            out.setdefault(r["g"], []).append(r["q"])
    med = lambda x: sorted(x)[len(x) // 2]
    return sorted(((g, len(x), med([q["m3"] for q in x]), sum(q["up"] for q in x) / len(x)) for g, x in out.items() if len(x) >= 5), key=lambda z: -z[2])


def show_sectors(sc):
    print("\n| القطاع | أسهم | وسيط 3 أشهر | فوق متوسط 200 |\n|---|---|---|---|")
    for g, n, x, u in sc:
        print(f"| {g} | {n} | {x:+.1%} | {u:.0%} |")


def show_size(z, sar=True):
    print(f"\n| الكمية | {z['q']:,} سهم (حدّها: {z['lim']}) |\n|---|---|\n| قيمة الصفقة | {z['value']:,.0f} $"
          + (f" ({z['value'] * SAR:,.0f} ريال)" if sar else "") + f"، {z['value'] / z['capital']:.0%} من رأس المال |")
    print(f"| الخسارة عند الوقف شاملة التكاليف | {z['loss']:,.0f} $ ({z['loss'] / z['capital']:.2%}) |")
    print(f"| الخسارة لو تكررت أسوأ فجوة | {z['gap']:,.0f} $ ({z['gap'] / z['capital']:.1%}) |\n| التكلفة ذهاباً وإياباً | {z['cost']:.2%} من قيمة الصفقة |")
    if not z["q"]:
        print("\n⛔ الكمية صفر: رأس المال صغير لهذا الوقف أو العمولة الدنيا تلتهم المخاطرة.")
    elif z["cost"] > 0.01:
        print("\n⚠️ التكلفة فوق 1%: العمولة الدنيا كبيرة على هذا الحجم.")


def show(r, a):
    q, b, t = r["q"], r["b"], r["t"]
    i = len(b["c"]) - 1
    print(f"\n# {r['n']} ({r['s']}): {r['op']}\n{r['why']}.\nإغلاق {q['d']}: {f2(q['c'])} $ ({q['p']:+.2%}) | القطاع: {r['g'] or 'غير محدد'} | السيولة {q['val'] / 1e6:,.0f} مليون $ يومياً")
    if r["gate"]:
        print(f"\n**الشروط الأربعة: {sum(o is True for o, _ in r['gate'])} من 4**")
        for label, (o, val) in zip(GATES, r["gate"]):
            print(f"- {'✅' if o else '❌' if o is False else '❔'} {label} ({val})")
    e = r["earn"]
    print(f"\n**موعد النتائج:** {e['text']}" + (" ⚠️ قريب، فلا دخول" if e["block"] else "" if e["checked"] else "، فتحقق منه قبل أي دخول"))
    if r["bt"]:
        x = r["bt"]["res"]
        print("\n| الاستراتيجية | إشارة الآن | صفقات | الرابحة | متوسط الصفقة | عائد سنوي | أقصى هبوط | الحكم |\n|---|---|---|---|---|---|---|---|")
        for k in tt.STRATS:
            z = x["all"][k]
            now = f"نعم، وقف {f2(r['sig'][k])}" if k in r["sig"] else "حالة مستمرة" if k == "trend200" and q["up"] else "لا"
            print(f"| {tt.STRATS[k][0]} | {now} | {z['n']} | {z['win']:.0%} | {z['avg']:+.2%} | {z['cagr']:+.1%} | {z['dd']:.0%} | {r['bt']['v'][k][1]} |")
        h = x["all"]["hold"]
        print(f"| شراء واحتفاظ | | | | | {h[0]:+.1%} | {h[1]:.0%} | للمقارنة |")
        print(f"الاختبار {x['all']['span'][0]} إلى {x['all']['span'][1]}، بقواعد الخطة نفسها: دخول فوق متوسط 100 وخروج تحته أو عند الوقف (متابعة الاتجاه بمتوسط 200). بلا شروط السوق والقوة والهدوء، وتكلفة {2 * (a.fee + a.slippage):.2f}% ذهاباً وإياباً.")
    c, lv = q["c"], r["lv"]
    print(f"\nRSI {f2(t['rsi14'][i])}، ADX {f2(t['adx'][i])}، ATR {f2(t['atr'][i])} ({q['vol']:.1%})، متوسط 50/100/200: {f2(t['s50'][i])} / {f2(q['s100'])} / {f2(t['s200'][i])}")
    print(f"الدعم {f2(max((p for p, _ in lv if p <= c), default=None))}، المقاومة {f2(min((p for p, _ in lv if p > c), default=None))}. "
          f"أسوأ فجوة افتتاح في 5 سنوات {r['gap'][0]:.1%}، وعدد الفجوات تحت −5%: {r['gap'][1]}.")
    if r["sig"]:
        p = r["plan"]
        print(f"\n**خطة الصفقة ({NAMES[p['k']]}):** مرجع الدخول {f2(c)} عند افتتاح الجلسة التالية، الوقف {f2(p['stop'])} (مخاطرة {(c - p['stop']) / c:.1%})، "
              f"والخروج عند أول إغلاق تحت متوسط 100 (الآن {f2(q['s100'])}) أو عند الوقف. تُلغى إن افتتح تحت الوقف.")
        z = aims(c, p["stop"], p["k"], extra(b, t))
        print(f"**مستويات المتابعة:** المقاومة {f2(z['res'])}، هدف 2R {f2(z['t2'])}، هدف 3R {f2(z['t3'])}. بلغ 2R نحو {z['hit']:.0%} من صفقات هذه الاستراتيجية. "
              "البيع عنده خفض متوسط الصفقة في الاختبار، فالخروج بالقاعدة وليس بالهدف.")
        if "size" in r:
            show_size(r["size"])
    if r["fund"]:
        fu = r["fund"]
        print(f"\n**us-filter:** {fu['text']}")
        if fu["prices"]:
            print(f"أقصى دخول استثماري {f2(fu['prices']['أقصى دخول'])}، والشراء المستهدف {f2(fu['prices']['الشراء المستهدف'])}")
        print("**الجمع بينهما:** " + pair(fu, bool(r["sig"]) and r["op"] in ("صفقة ورقية", "مرشح لصفقة")))
    else:
        print(f"\n**us-filter:** لم يُطبق: {r['fund_err']}")
    if a.shariah is None:
        print("الشرعية: لم تُؤكد. تحقق من قائمتين ثم أعد الأمر مع --shariah ok أو no.")


def spark(px):
    lo, hi = min(px), max(px)
    pts = " ".join(f"{2 + i * 116 / (len(px) - 1):.1f},{30 - (v - lo) / ((hi - lo) or 1) * 26:.1f}" for i, v in enumerate(px))
    return f'<svg class="sp" viewBox="0 0 120 34" role="img" aria-label="السعر في 120 جلسة"><polyline points="{pts}"/></svg>'


def scan_page(m, sc, idx, ready, strong, note):
    e = html.escape
    ok_ = m["up"] > BREADTH
    tile = lambda k, v, s: f'<div class="tile"><span>{e(k)}</span><b><bdi dir="ltr">{e(v)}</bdi></b><small>{e(s)}</small></div>'
    tiles = tile("أسهم فوق متوسط 200", f"{m['up']:.0%}", f"الجلسة السابقة {m['up1']:.0%}، والمطلوب أكثر من 50%")
    tiles += "".join(tile(x["n"], f"{x['c']:,.2f}", f"عن متوسط 200: {x['gap']:+.1%}") for x in idx if x)
    big = max([abs(x[2]) for x in sc] + [0.01])
    bar = "".join(f'<div>{e(g)}</div><div class="bt" title="{e(g)}: {x:+.1%} في 3 أشهر، و{u:.0%} من {n} سهماً فوق متوسط 200"><i></i>'
                  f'<b class="{"neg" if x < 0 else "pos"}" style="width:{abs(x) / big * 36:.1f}%"></b><span class="{"neg" if x < 0 else "pos"}" '
                  f'style="--w:{abs(x) / big * 36:.1f}%">{x:+.1%}</span></div>' for g, n, x, u in sc)

    def rows(xs, sig):
        out = ""
        for r in xs:
            q = r["q"]
            cells = [f"{q['c']:,.2f}", f"{q['mom']:+.0%}", f"{q['vol']:.1%}"]
            extra = f"<td>{e('، '.join(NAMES[k] for k in r['sig']))}</td><td>{max(r['sig'].values()):,.2f}</td>" if sig else ""
            out += (f"<tr><td><b>{e(r['s'])}</b> <small>{e(r['n'])}</small></td><td>{e(r['g'])}</td><td>{spark(r['px'])}</td>"
                    + "".join(f'<td><bdi dir="ltr">{x}</bdi></td>' for x in cells) + extra + f"<td><bdi>{q['s100']:,.2f}</bdi></td><td>{e(r.get('ed', ''))}</td></tr>")
        return out
    head = "<th>السهم</th><th>القطاع</th><th>120 جلسة</th><th>الإغلاق $</th><th>قوة سنة</th><th>تذبذب يومي</th>"
    table = lambda xs, sig: (f'<div class="card"><table><tr>{head}{"<th>الإشارة</th><th>الوقف</th>" if sig else ""}<th>متوسط 100</th><th>النتائج</th></tr>{rows(xs, sig)}</table></div>'
                             if xs else '<div class="card">لا يوجد. القائمة الفارغة نتيجة صحيحة.</div>')
    return SCAN.replace("@D", m["d"]).replace("@OK", "مناسبة للدخول" if ok_ else "غير مناسبة للدخول").replace("@IC", "✓" if ok_ else "✕").replace("@TILES", tiles).replace(
        "@BARS", bar).replace("@READY", table(ready, True)).replace("@STRONG", table(strong[:30], False)).replace("@NOTE", e(note))


SCAN = """<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>المضارب الأمريكي</title><style>
:root{color-scheme:light dark;--bg:#f9f9f9;--sf:#fff;--tx:#191919;--t2:#666;--gr:#e7e7e7;--ax:#c2c2c2;--a:#257de0;--neg:#dc3c3d}
@media(prefers-color-scheme:dark){:root{--bg:#0b0b0b;--sf:#191919;--tx:#efefef;--t2:#9c9c9c;--gr:#303030;--ax:#474747;--a:#338ced}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:16px/1.7 "Noto Sans Arabic","Segoe UI",Tahoma,sans-serif}main{max-width:1080px;margin:auto;padding:28px 16px}
h1{font-size:26px;margin:0}h2{font-size:18px;margin:32px 0 8px}small,.sub{color:var(--t2)}.op{font-size:22px;font-weight:700;margin:16px 0}
.card{background:var(--sf);border:1px solid var(--gr);border-radius:8px;padding:16px;overflow-x:auto}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px}.tile{background:var(--sf);border:1px solid var(--gr);border-radius:8px;padding:12px 16px}.tile span,.tile small{display:block;color:var(--t2);font-size:13px}.tile b{font-size:24px}
.bars{display:grid;grid-template-columns:minmax(120px,auto) 1fr;gap:8px 14px;font-size:14px;align-items:center}.bt{position:relative;height:20px;direction:ltr}.bt *{position:absolute}.bt i{left:50%;top:-4px;bottom:-4px;width:1px;background:var(--ax)}
.bt b{top:3px;height:14px}.bt b.pos{left:50%;background:var(--a);border-radius:0 4px 4px 0}.bt b.neg{right:50%;background:var(--neg);border-radius:4px 0 0 4px}.bt span{line-height:20px;font-variant-numeric:tabular-nums}.bt span.pos{left:calc(50% + var(--w) + 6px)}.bt span.neg{right:calc(50% + var(--w) + 6px)}
table{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums}th,td{padding:7px 8px;text-align:right;border-bottom:1px solid var(--gr);white-space:nowrap}th{color:var(--t2);font-weight:500}.sp{width:120px;height:34px;direction:ltr}.sp polyline{fill:none;stroke:var(--a);stroke-width:2;stroke-linejoin:round}
</style></head><body><main><h1>المضارب الأمريكي</h1><div class="sub">على إغلاق @D، أسهم S&amp;P 500</div><div class="op">@IC حالة السوق: @OK</div><div class="tiles">@TILES</div>
<h2>إشارة مع الشروط الأربعة</h2>@READY<h2>قائمة الانتظار: قوية وهادئة وفوق متوسط 100</h2>@STRONG<h2>القطاعات: وسيط التغير في 3 أشهر</h2><div class="card"><div class="bars">@BARS</div></div>
<p class="sub">@NOTE</p><p class="sub">الشرعية والقوائم المالية لم تُفحص في المسح. تحليل تعليمي وليس توصية مرخصة.</p></main></body></html>"""


# ---------- الأوامر ----------
IDX = (("SPY", "S&P 500 (SPY)"), ("QQQ", "ناسداك 100 (QQQ)"), ("SPUS", "الصندوق المتوافق SPUS"), ("^VIX", "مؤشر الخوف VIX"))


def cmd_market(a):
    show_clock()
    res = survey(a.csv_dir, a.fresh)
    m = market(res)
    show_market(m, res, [index_line(s, n, a.csv_dir) for s, n in IDX] if m else [])
    if m:
        show_sectors(sectors(res, m))


def picks(res, m, a):
    """المرشحون بعد الشروط: (كل من اجتاز شروط السهم، إشارة جاهزة، إشارة أوقفتها النتائج، الانتظار، حالة السوق)."""
    today = dt.datetime.now(ud.NY).date()
    pool = [r for r in res if "q" in r and r["q"]["d"] == m["d"] and r["q"]["val"] >= MIN_VALUE and (r["g"] != "المالية" or a.financials)
            and all(o for o, _ in gates(r["q"], m)[1:])]
    pool.sort(key=lambda r: -r["q"]["mom"])
    good = m["up"] > BREADTH
    first = sorted(pool, key=lambda r: not (r["sig"] or r["x"]["sup"]))[:40]   # أصحاب الإشارة أولاً، ثم أقوى المنتظرين. وتيرة هادئة مع الموقع
    with ThreadPoolExecutor(3) as ex:
        dates = list(ex.map(lambda r: (None, False, "غير معروف") if a.csv_dir else ud.earnings(r["s"]), first))
    for r in pool:
        r["ed"], r["near"], r["known"] = "لم يُفحص", False, False
    for r, (d, known, text) in zip(first, dates):
        r["ed"], r["known"] = text, known
        r["near"] = d is not None and ud.sessions_between(today, dt.date.fromisoformat(d)) <= EARN_BLOCK
    ready = [r for r in pool if good and r["sig"] and not r["near"]]
    held = [r for r in pool if good and r["sig"] and r["near"]]
    strong = [r for r in pool if r not in ready]
    return pool, ready, held, strong, good


def cmd_scan(a):
    show_clock()
    res = survey(a.csv_dir, a.fresh)
    m = market(res)
    idx = [index_line(s, n, a.csv_dir) for s, n in IDX] if m else []
    show_market(m, res, idx)
    if not m:
        sys.exit(1)
    sc = sectors(res, m)
    show_sectors(sc)
    pool, ready, held, strong, good = picks(res, m, a)
    print(f"\n## إشارة مع الشروط الأربعة: {len(ready)}")
    for r in ready:
        print(f"- {r['s']} {r['n']} ({r['g']}): {f2(r['q']['c'])} $، {'، '.join(NAMES[k] for k in r['sig'])}، الوقف {f2(max(r['sig'].values()))}، "
              f"الخروج تحت {f2(r['q']['s100'])}، النتائج: {r['ed']}")
    if held:
        print("\nإشارة أوقفتها نتائج قريبة: " + "، ".join(f"{r['s']} ({r['ed']})" for r in held))
    if not good and any(r["sig"] for r in pool):
        print("\nإشارات أوقفتها حالة السوق: " + "، ".join(r["s"] for r in pool if r["sig"]))
    print(f"\n## قائمة الانتظار (قوية وهادئة وفوق متوسط 100): {len(strong)}\n" + "، ".join(r["s"] for r in strong[:40]) + ("…" if len(strong) > 40 else ""))
    note = ("قطاع المالية مستبعد من القائمتين لأن أغلبه بنوك وتأمين تقليدي. " if not a.financials else "") + (
        f"مواعيد نتائج غير معروفة: {'، '.join(r['s'] for r in ready if not r['known'])}." if any(not r["known"] for r in ready) else "")
    print("\n" + note + "\nلم تُفحص الشرعية ولا القوائم. شغّل check على المرشحين مع --sah.")
    if a.html:
        with open(a.html, "w", encoding="utf-8") as fh:
            fh.write(scan_page(m, sc, idx, ready, strong, note))
        print(f"الصفحة: {a.html}")


def cmd_check(a):
    show_clock()
    uni = {s: (n, g) for s, n, g in ud.universe()} if os.path.exists(ud.UNIVERSE) else {}
    res = survey(a.csv_dir, a.fresh) if uni and not a.no_market else []
    m = market(res) if res else None
    if m:
        print(f"حالة السوق على إغلاق {m['d']}: {m['up']:.0%} فوق متوسط 200، {'مناسبة' if m['up'] > BREADTH else 'غير مناسبة'}.")
    elif res:
        show_market(None, res, [])
    for s in map(str.upper, a.symbols):
        n, g = uni.get(s, (s, ""))
        try:
            r = study(s, n, g, a, m)
        except ud.SourceError as x:
            print(f"\n# {s}\nلم يُفحص: {x}")
            continue
        show(r, a)
        if a.html and r["bt"]:
            write_html(r, a, a.html if len(a.symbols) == 1 else a.html.replace(".html", f"-{s}.html"))


def write_html(r, a, path):
    b, t, q = r["b"], r["t"], r["q"]
    k, x, s = slice(-250, None), r["bt"]["res"], tt.sma(b["c"], 100)
    p = r.get("plan")
    data = {"d": [str(z) for z in b["d"][k]], "s": [b["c"][k], s[k], t["s200"][k]], "n": ["الإغلاق", "متوسط 100 (خط الخروج)", "متوسط 200"],
            "up": min((z for z, _ in r["lv"] if z > q["c"]), default=None), "dn": max((z for z, _ in r["lv"] if z <= q["c"]), default=None)}
    head = ["الاستراتيجية", "الحكم", "إشارة الآن", "صفقات", "نسبة الربح", "متوسط الصفقة", "عائد سنوي", "أقصى هبوط"]
    body = [[tt.STRATS[z][0], r["bt"]["v"][z][1], f"نعم، وقف {f2(r['sig'][z])}" if z in r["sig"] else "لا", str(w["n"]), f"{w['win']:.0%}", f"{w['avg']:+.2%}",
             f"{w['cagr']:+.1%}", f"{w['dd']:.0%}"] for z in tt.STRATS for w in [x["all"][z]]]
    hold = [("شراء واحتفاظ", x["all"]["hold"][0])]
    notes = [f"{'✓' if o else '✕'} {lab} ({val})" for lab, (o, val) in zip(GATES, r["gate"] or [])]
    notes += [f"الخطة: دخول {f2(q['c'])}، وقف {f2(p['stop'])}، خروج تحت متوسط 100."] if p else ["لا خطة: لا توجد إشارة."]
    notes.append(f"أسوأ فجوة افتتاح في 5 سنوات {r['gap'][0]:.1%}. الوقف لا يحمي منها.")
    vs = f"us-filter: {r['fund']['text']}" if r["fund"] else f"us-filter لم يُطبق: {r['fund_err']}"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(tt.page(f"{r['n']} ({r['s']})", f"إغلاق {q['d']}: {f2(q['c'])} $", r["op"], r["why"], vs, "السعر في آخر 250 جلسة", data,
                         "العائد السنوي بعد التكاليف", [(tt.STRATS[z][0], x["all"][z]["cagr"]) for z in tt.STRATS] + hold, head, body, notes))
    print(f"\nالصفحة: {path}")


def cmd_quote(a):
    show_clock()
    print("\n| السهم | السعر | وقته (نيويورك) | التغير | خارج الجلسة | المصدر |\n|---|---|---|---|---|---|")
    bad = 0
    for s in map(str.upper, a.symbols):
        try:
            q = ud.quote(s)
        except ud.SourceError as e:
            bad += 1
            print(f"| {s} | تعذر | | | | {e} |")
            continue
        tm = q["time"].strftime("%m-%d %H:%M") if hasattr(q["time"], "strftime") else q["time"]
        chg = f"{q['price'] / q['prev'] - 1:+.2%}" if q["prev"] else ""
        ext = f"{q['ext']:,.2f} ({q['ext'] / q['price'] - 1:+.1%}) {q['ext_time']:%H:%M}" if q["ext"] else ""
        print(f"| {q['name']} ({s}) | {q['price']:,.2f} | {tm} | {chg} | {ext} | {q['src']} |")
    sys.exit(1 if bad == len(a.symbols) else 0)


def cmd_size(a):
    if not 0 < a.stop < a.entry:
        sys.exit("الوقف يجب أن يكون أقل من سعر الدخول. الأداة للشراء فقط.")
    show_size(size(a.capital, a.entry, a.stop, a.risk, a.max_position, -abs(a.gap) / 100, fee=a.fee, slip=a.slippage, min_fee=a.min_fee))


def check_sah(p, a):
    now = dt.datetime.now(ud.KSA)
    if len(a.sah.split(",")) != 6 or not re.fullmatch(r"\d{4}-\d\d", a.sah_month or ""):
        p.error("--sah يحتاج 6 عوائد، ومعه --sah-month بصيغة 2026-12")
    y, mo = map(int, a.sah_month.split("-"))
    if not 0 <= (now.year - y) * 12 + now.month - mo <= 1:
        p.error(f"عائد صح بتاريخ {a.sah_month} ليس حديثاً")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)

    def money(q, need=False):
        q.add_argument("--capital", type=float, required=need, help="رأس مال المضاربة بالدولار")
        q.add_argument("--risk", type=float, default=0.5, help="المخاطرة %% من رأس المال")
        q.add_argument("--max-position", type=float, default=20, help="سقف الصفقة %%")
        q.add_argument("--fee", type=float, default=FEE, help="عمولة الجهة %% شاملة الضريبة وفرق العملة إن تكرر")
        q.add_argument("--slippage", type=float, default=SLIP)
        q.add_argument("--min-fee", type=float, default=0, help="أدنى عمولة للأمر بالدولار")

    def data(q):
        q.add_argument("--csv-dir", help="مجلد ملفات SYMBOL.csv بدل الشبكة")
        q.add_argument("--fresh", action="store_true", help="أعد المسح ولو وُجد مسح محفوظ لهذا الإغلاق")
    q = s.add_parser("market")
    data(q)
    q.set_defaults(fn=cmd_market)
    q = s.add_parser("scan")
    data(q)
    q.add_argument("--html")
    q.add_argument("--financials", action="store_true", help="أدخل قطاع المالية")
    q.set_defaults(fn=cmd_scan)
    q = s.add_parser("check")
    q.add_argument("symbols", nargs="+")
    data(q)
    money(q)
    q.add_argument("--no-market", action="store_true")
    q.add_argument("--log", default=os.environ.get("US_LOG_DIR", "us-trader-log"), help="مجلد السجل الأمامي. دونه لا يصل الرأي إلى «مرشح لصفقة»")
    q.add_argument("--earnings", metavar="YYYY-MM-DD", help="موعد النتائج إن عرفته من الشركة")
    q.add_argument("--sah", help="آخر 6 عوائد شهرية لصكوك صح، كما في us-filter")
    q.add_argument("--sah-month", help="شهر أحدث عائد")
    q.add_argument("--year", type=int, default=2027)
    for k in ("shariah", "audit", "related"):
        q.add_argument("--" + k, choices=["ok", "no"])
    q.add_argument("--html")
    q.set_defaults(fn=cmd_check)
    q = s.add_parser("quote")
    q.add_argument("symbols", nargs="+")
    q.set_defaults(fn=cmd_quote)
    q = s.add_parser("size")
    q.add_argument("--entry", type=float, required=True)
    q.add_argument("--stop", type=float, required=True)
    q.add_argument("--gap", type=float, default=10, help="أسوأ فجوة متوقعة %%")
    money(q, True)
    q.set_defaults(fn=cmd_size)
    q = s.add_parser("universe")
    q.set_defaults(fn=lambda a: print("عدد الأسهم {}، وبلا قطاع {}".format(*ud.refresh_universe())))
    a = p.parse_args()
    if a.cmd == "check":
        if len(a.symbols) > 1 and any((a.shariah, a.audit, a.related, a.earnings)):
            p.error("نتائج التحقق وموعد النتائج تخص سهماً واحداً، فمرر رمزاً واحداً معها")
        if a.sah:
            check_sah(p, a)
    try:
        a.fn(a)
    except ud.SourceError as e:
        sys.exit(f"تعذر المصدر: {e}\nلا تتحايل عليه، ولا تستخدم سعراً قديماً. اطلب السماح بالموقع أو ملفات CSV.")


if __name__ == "__main__":
    main()
