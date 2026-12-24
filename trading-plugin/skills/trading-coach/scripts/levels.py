#!/usr/bin/env python3
"""شارت السهم، والفوليوم بروفايل، والدعم والمقاومة الأسبوعية والشهرية. للعرض فقط: لا تدخل في الشروط ولا الرأي ولا الوقف ولا الأهداف.

python3 levels.py 2222 AAPL                       # جدول المستويات وحده لعدة أسهم
python3 levels.py 2222 --chart                    # ومعه chart-2222.html وchart-2222.png
python3 levels.py 2222 --chart --out DIR --name "أرامكو"

الشارت اليومي بالأسعار المعدلة للتوزيعات كما في فحص الأدوات، فمتوسط 100 فيه هو خط الخروج نفسه.
الشارت الأسبوعي والمستويات بأسعار معدلة للتقسيم دون التوزيعات، فتطابق السعر المعروض في منصة المستخدم.
المقاومة قمة أسبوعية (أعلى من 4 أسابيع قبلها وبعدها، خلال 3 سنوات) أو شهرية (3 أشهر قبلها وبعدها، خلال 10 سنوات).
لا تُعد القمة مستوى قبل اكتمال المدة بعدها، فقمة الأسابيع الأخيرة لا تظهر. والدعم مثلها من القيعان.
التعريف مثبت قبل اختباره، فلا يُضبط. نتيجة الاختبار في ملف الأدلة لمهارتي المضاربة.
الفوليوم بروفايل لآخر 120 جلسة على الشارت اليومي. اختُبر على السوقين ولم يثبت أنه يحسّن أي مسار.
الصورة تحتاج Node وPlaywright. إن لم يتوفرا تبقى صفحة HTML.
"""
import argparse
import csv
import datetime as dt
import html
import json
import math
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request

URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}?period1={}&period2={}&interval=1d&events=split"
KINDS = (("w", "أسبوعي", 4, 156), ("m", "شهري", 3, 120))
NOTE = "للعرض فقط، ولا تغيّر الرأي ولا الوقف ولا الخروج. لم يثبت في الاختبار أن انتظارها أو البيع عندها يحسّن النتيجة."


def is_saudi(s):
    return s.upper().endswith(".SR") or (s.isdigit() and len(s) == 4)


def name_of(s):
    """اسم الشركة السعودية من قائمة المهارة إن وُجدت، وإلا None."""
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets", "tasi_symbols.csv")
    if not is_saudi(s) or not os.path.exists(p):
        return None
    with open(p, encoding="utf-8-sig", newline="") as fh:
        return next((r[1] for r in csv.reader(fh) if r and r[0] == s[:4]), None)


def rows_of(res, now=None):
    """[تاريخ، افتتاح، أعلى، أدنى، إغلاق، حجم، معامل التوزيعات] للجلسات المكتملة. الأسعار غير معدلة للتوزيعات."""
    if "timestamp" not in res:
        return []
    k, m = res["indicators"]["quote"][0], res["meta"]
    adj = (res["indicators"].get("adjclose") or [{}])[0].get("adjclose") or k["close"]
    off, n, out = m.get("gmtoffset", 0), len(res["timestamp"]), {}
    on = lambda t: dt.datetime.fromtimestamp(t + off, dt.timezone.utc).date()
    for i, t in enumerate(res["timestamp"]):
        c = k["close"][i]
        if not c and i == n - 1 and m.get("regularMarketPrice") and on(m.get("regularMarketTime", 0)) == on(t):
            c = m["regularMarketPrice"]         # المصدر يترك الإغلاق الأخير فارغاً أحياناً، وهو في meta
        if c and c > 0:
            o, h, lo = (k[x][i] or c for x in ("open", "high", "low"))
            f = adj[i] / c if adj[i] and k["close"][i] else 1.0
            out[on(t)] = [on(t), o, max(o, h, lo, c), min(o, h, lo, c), c, k["volume"][i] or 0, f]
    days = sorted(out)
    end = m.get("currentTradingPeriod", {}).get("regular", {}).get("end")
    if days and end and (now or time.time()) < end + 1200 and days[-1] == on(end):
        days.pop()
    return [out[d] for d in days]


def fetch(sym):
    y = sym.upper() if not is_saudi(sym) else sym[:4] + ".SR"
    # بيانات تاسي قبل 2014 في هذا المصدر كثيرة الأخطاء
    start = dt.date(2014, 1, 1) if is_saudi(sym) else dt.date.today() - dt.timedelta(days=int(365.25 * 11))
    p1 = int(dt.datetime.combine(start, dt.time(), dt.timezone.utc).timestamp())
    q = urllib.request.Request(URL.format(urllib.parse.quote(y.replace(".", "-") if not is_saudi(sym) else y), p1, int(time.time())),
                               headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(q, timeout=30) as r:
        rows = rows_of(json.load(r)["chart"]["result"][0])
    if is_saudi(sym):
        import fetch_prices as fp               # تنظيف أخطاء تاسي نفسه في مدرب المضاربة
        f = {x[0]: x[6] for x in rows}
        rows = [[*x[:6], f[x[0]]] for x in fp.clean_saudi([x[:6] for x in rows])[0]]
    return rows


def periods(rows, kind, saudi):
    """شموع أسبوعية أو شهرية: [أول يوم، افتتاح، أعلى، أدنى، إغلاق]. أسبوع تاسي يبدأ الأحد."""
    out, key = [], None
    for d, o, h, lo, c, *_ in rows:
        k = (d.year, d.month) if kind == "m" else tuple((d + dt.timedelta(saudi)).isocalendar())[:2]
        if k != key:
            out.append([d, o, h, lo, c])
            key = k
        else:
            x = out[-1]
            x[2], x[3], x[4] = max(x[2], h), min(x[3], lo), c
    return out


def levels(rows, saudi, close=None):
    """{'w': (مقاومة، دعم)، 'm': ...}، وكل مستوى (السعر، تاريخ أول الفترة) أو None."""
    c, out = close or rows[-1][4], {}
    for kind, _, wing, look in KINDS:
        p = periods(rows, kind, saudi)
        last, hi, lo = len(p) - 1, [], []
        for j in range(max(wing, last - look), last - wing):   # الفترة الجارية لم تكتمل، فلا تُحسب ضمن الجناح
            near = p[j - wing:j + wing + 1]
            if p[j][2] == max(x[2] for x in near) and p[j][2] > c:
                hi.append((p[j][2], p[j][0]))
            if p[j][3] == min(x[3] for x in near) and p[j][3] <= c:
                lo.append((p[j][3], p[j][0]))
        # عند تساوي السعر يُعرض الأحدث
        out[kind] = (min(hi, key=lambda z: (z[0], -z[1].toordinal()), default=None), max(lo, default=None))
    return out


VP_DAYS, VP_AREA, VP_STEP = 120, 0.70, math.log(1.01)      # كما اختُبر: شرائح 1%، ومنطقة القيمة 70% من الحجم
VP_NOTE = {True: "الفوليوم بروفايل للعرض فقط: اختُبر على تاسي (2015–2026) ولم يثبت أنه يحسّن المضاربة أو التجميع أو الارتداد، فلا يغيّر الرأي ولا الوقف.",
           False: "الفوليوم بروفايل للعرض فقط: اختُبر على أسهم S&P 500 (2006–2026) ولم يثبت أنه يحسّن المضاربة أو الارتداد، فلا يغيّر الرأي ولا الوقف."}   # هل السهم سعودي؟


def profile(rows, n=VP_DAYS):
    """الفوليوم بروفايل بأسعار الشارت اليومي: {poc, val, vah, bins: [(من، إلى، حجم)]}، أو None إن نقصت الجلسات أو الكميات.
    حجم كل يوم يوزع بالتساوي بين أدناه وأعلاه، لأن المصدر لا يعطي تاريخاً طويلاً داخل اليوم."""
    w = rows[-n:]
    if len(w) < n or sum(1 for x in w if x[5]) < 0.8 * n:
        return None
    g = {}
    for x in w:
        if not x[5]:
            continue
        a, b = math.log(x[3] * x[6]) / VP_STEP, math.log(x[2] * x[6]) / VP_STEP
        v = x[5] / x[6]                          # الكمية بعكس معامل السعر، فتبقى قيمة التداول كما هي
        for k in range(math.floor(a), math.floor(b) + 1):
            g[k] = g.get(k, 0) + (v * (min(b, k + 1) - max(a, k)) / (b - a) if math.floor(b) > math.floor(a) else v)
    p = max(g, key=lambda k: (g[k], -k))
    lo = hi = p
    got, tot = g[p], sum(g.values())
    while got < VP_AREA * tot and (lo > min(g) or hi < max(g)):
        up, dn = (g.get(hi + 1, 0) if hi < max(g) else -1), (g.get(lo - 1, 0) if lo > min(g) else -1)
        if up >= dn:
            hi, got = hi + 1, got + up
        else:
            lo, got = lo - 1, got + dn
    e = lambda k: math.exp(k * VP_STEP)
    return {"poc": e(p + .5), "val": e(lo), "vah": e(hi + 1), "bins": [(e(k), e(k + 1), v) for k, v in sorted(g.items())]}


def where(q, c):
    return "فوق منطقة القيمة" if c > q["vah"] else "تحت منطقة القيمة" if c < q["val"] else "داخل منطقة القيمة"


def profile_text(rows, saudi):
    q = profile(rows)
    if not q:
        return f"**الفوليوم بروفايل:** غير متاح، يحتاج {VP_DAYS} جلسة كمياتها منشورة."
    return (f"**الفوليوم بروفايل** (آخر {VP_DAYS} جلسة، أسعار معدلة للتوزيعات): POC أكثر سعر تداولاً {q['poc']:,.2f}، "
            f"ومنطقة القيمة 70% من {q['val']:,.2f} إلى {q['vah']:,.2f}. الإغلاق {where(q, rows[-1][4] * rows[-1][6])}.\n{VP_NOTE[saudi]}")


def cell(z, c, web=False):
    pct = f"{z[0] / c - 1:+.1%}" if z else ""
    return f"{z[0]:,.2f} ({f'<bdi dir=ltr>{pct}</bdi>' if web else pct})، " + (f"<span style=white-space:nowrap>{z[1]:%Y-%m}</span>" if web else f"{z[1]:%Y-%m}") if z else "لا مستوى مكتمل"


def table(rows, saudi):
    lv, c = levels(rows, saudi), rows[-1][4]
    body = "\n".join(f"| {name} | {cell(lv[k][0], c)} | {cell(lv[k][1], c)} |" for k, name, *_ in KINDS)
    return (f"**المستويات الأسبوعية والشهرية** (السعر الفعلي {c:,.2f}، إغلاق {rows[-1][0]})\n\n"
            f"| الإطار | أقرب مقاومة | أقرب دعم |\n|---|---|---|\n{body}\n\n{NOTE}\n\n{profile_text(rows, saudi)}")


def text(sym, name=None, out=None):
    """جدول المستويات لسهم واحد، ومعه الشارت إن حُدد المجلد out. أي عطل يعيد سطراً ولا يوقف الفحص."""
    try:
        rows = fetch(sym)
        t = table(rows, is_saudi(sym))
    except Exception as x:  # عرض إضافي: لا يُسقط فحصاً اكتمل
        return f"**الشارت والمستويات:** تعذر جلب بياناتهما ({x})."
    if out is None:
        return t
    try:
        return t + "\n\n" + save(sym, rows, name, out)
    except Exception as x:
        return t + f"\n\nالشارت: تعذر رسمه ({x})."


WIDE, SLIM = (900, 48, 700), (400, 46, 250)     # للكمبيوتر وللجوال: عرض الرسم، وبداية الشموع ونهايتها
W, L_, R_ = WIDE                                # اليسار للأسعار واليمين للأسماء


def both(draw, wide, slim):
    """الرسم مرتين: عريض للكمبيوتر، وضيق بشموع أقل للجوال. الصفحة تعرض المناسب لعرض الشاشة."""
    global W, L_, R_
    try:
        W, L_, R_ = SLIM
        small = draw(slim).replace("أسبوعية وشهرية", "للإطارين").replace("أسبوعي وشهري", "للإطارين")
    finally:
        W, L_, R_ = WIDE
    return f'<div class="wide">{draw(wide)}</div><div class="slim">{small}</div>'


def axis(lo, hi, y):
    """خطوط أسعار خفيفة عند أرقام مدوّرة."""
    raw = (hi - lo) / 5 or 1
    p = 10 ** math.floor(math.log10(raw))
    step = next(k * p for k in (1, 2, 5, 10) if k * p >= raw)
    v, out = math.ceil(lo / step) * step, ""
    while v <= hi:
        t = f"{v:,.{max(0, -math.floor(math.log10(step)))}f}"
        out += f'<path class="gr" d="M{L_} {y(v):.1f}H{R_}"/><text class="px" x="{L_ - 8}" y="{y(v) + 5:.1f}">{t}</text>'
        v += step
    return out


def candles(p, y, unit):
    w, out = (R_ - L_) / len(p), ""
    for i, (d, o, h, lo, c, *_) in enumerate(p):
        x = L_ + (i + .5) * w
        out += (f'<g class="{"u" if c >= o else "n"}"><title>{unit} {d}: افتتاح {o:,.2f}، أعلى {h:,.2f}، أدنى {lo:,.2f}، إغلاق {c:,.2f}</title>'
                f'<path d="M{x:.1f} {y(h):.1f}V{y(lo):.1f}"/><rect x="{x - w * .36:.1f}" y="{y(max(o, c)):.1f}" width="{w * .72:.1f}" height="{max(1, abs(y(o) - y(c))):.1f}"/></g>')
    return out


def tags(items, y, top=12):
    """أسماء الخطوط على اليمين دون تداخل: (القيمة، الاسم، الصنف)."""
    out, ty = "", top - 18
    for v, name, k in sorted(items, key=lambda q: -q[0]):
        ty = max(y(v) + 5, ty + 18)
        out += f'<path class="{k}" d="M{R_ + 2} {y(v):.1f}L{R_ + 14} {ty - 5:.1f}"/><text class="lb" x="{W}" y="{ty:.1f}">{name}: {v:,.2f}</text>'
    return out


def svg(body, h, label):
    return f'<div class="sc"><svg viewBox="0 -4 {W} {h}" role="img" aria-label="{label}">{body}</svg></div>'


def daily(rows, n=250):
    """شموع آخر سنة مع متوسطي 100 و200 والحجم، بأسعار معدلة للتوزيعات."""
    a = [[r[0], *(x * r[6] for x in r[1:5]), r[5]] for r in rows]
    c = [r[4] for r in a]
    p, first = a[-n:], max(0, len(a) - n)
    ma = {k: [sum(c[i - k + 1:i + 1]) / k if i >= k - 1 else None for i in range(first, len(c))] for k in (100, 200)}
    seen = [v for m in ma.values() for v in m if v]
    q = profile(rows)
    lo, hi = min([x[3] for x in p] + seen), max([x[2] for x in p] + seen)
    H, w = 300, (R_ - L_) / len(p)
    y = lambda v: 12 + (hi - v) / ((hi - lo) or 1) * (H - 24)
    out = axis(lo, hi, y)
    if q:                                       # خلف الشموع، من حافة الأسعار إلى الداخل
        big = max(v for *_, v in q["bins"])
        for a0, b0, v in q["bins"]:
            top, low = y(min(b0, hi)), y(max(a0, lo))
            if low - top > .2:
                inside = q["val"] * .9999 <= a0 and b0 <= q["vah"] * 1.0001
                out += (f'<rect class="vp{" va" if inside else ""}" x="{L_}" y="{top:.1f}" width="{v / big * (R_ - L_) * .3:.1f}" height="{max(.5, low - top - .6):.1f}">'
                        f'<title>من {a0:,.2f} إلى {b0:,.2f}: {v / sum(z for *_, z in q["bins"]):.1%} من الحجم</title></rect>')
        out += f'<path class="poc" d="M{L_} {y(q["poc"]):.1f}H{R_}"/>'
    out += candles(p, y, "يوم")
    for k, m in ma.items():
        pts = " ".join(f"{L_ + (i + .5) * w:.1f},{y(v):.1f}" for i, v in enumerate(m) if v)
        out += f'<polyline class="ma a{k}" points="{pts}"/>' if pts else ""
    out += tags([(c[-1], "الإغلاق", "tk")] + [(m[-1], f"متوسط {k}", f"ma a{k}") for k, m in ma.items() if m[-1]] + ([(q["poc"], "POC", "poc")] if q else []), y)
    top = max(x[5] for x in p)
    if top:
        out += "".join(f'<rect class="vol" x="{L_ + (i + .5) * w - w * .36:.1f}" y="{H + 64 - x[5] / top * 54:.1f}" width="{w * .72:.1f}" height="{x[5] / top * 54:.1f}"/>' for i, x in enumerate(p))
        out += f'<text class="lb" x="{W}" y="{H + 60}">الحجم</text>'
    last = -99                                  # بداية كل شهرين تقريباً
    for i, x in enumerate(p):
        if i and x[0].month != p[i - 1][0].month and x[0].month % 2 and L_ + i * w - last > 60:
            last = L_ + (i + .5) * w
            out += f'<text class="tx" x="{last:.1f}" y="{H + 82}">{x[0]:%Y-%m}</text>'
    return svg(out, H + 92, "شارت يومي")


def weekly(rows, saudi, n=156):
    """شموع 3 سنوات مع أقرب دعم ومقاومة أسبوعية وشهرية."""
    p, lv = periods(rows, "w", saudi)[-n:], levels(rows, saudi)
    lo, hi = min(x[3] for x in p), max(x[2] for x in p)
    pad, spots = (hi - lo) * 0.25, []
    for k, *_ in KINDS:
        for i, z in enumerate(lv[k]):
            if not z or not lo - pad <= z[0] <= hi + pad:   # مستوى بعيد جداً يضغط الشموع، فيبقى في الجدول وحده
                continue
            word = ("أسبوعية", "شهرية") if i == 0 else ("أسبوعي", "شهري")
            same = next((q for q in spots if abs(q[0] / z[0] - 1) < 1e-6), None)
            if same:                            # مستوى واحد للإطارين يُكتب مرة واحدة
                same[1], same[2] = f"{same[1]} و{word[1]}", "lv m"
            else:
                spots.append([z[0], ("مقاومة " if i == 0 else "دعم ") + word[k == "m"], f"lv {k}"])
    lo, hi = min([lo] + [q[0] for q in spots]), max([hi] + [q[0] for q in spots])
    H, w = 340, (R_ - L_) / len(p)
    y = lambda v: 12 + (hi - v) / ((hi - lo) or 1) * (H - 24)
    out = axis(lo, hi, y) + candles(p, y, "أسبوع") + "".join(f'<path class="{k}" d="M{L_} {y(v):.1f}H{R_ + 4}"/>' for v, _, k in spots)
    out += tags(spots, y)
    out += "".join(f'<text class="tx" x="{L_ + (i + .5) * w:.1f}" y="{H + 16}">{q[0].year}</text>' for i, q in enumerate(p) if i > 5 and q[0].year != p[i - 1][0].year)
    return svg(out, H + 26, "شارت أسبوعي مع المستويات")


def section(sym, rows, name=None):
    s, c = is_saudi(sym), rows[-1][4]
    lv = levels(rows, s)
    q = profile(rows)
    vp = (f"الأعمدة الرمادية على اليسار فوليوم بروفايل آخر {VP_DAYS} جلسة، والأغمق منطقة القيمة، والخط المنقط POC." if q
          else f"الفوليوم بروفايل غير متاح، يحتاج {VP_DAYS} جلسة كمياتها منشورة.")
    vt = (f"<table><tr><th>الفوليوم بروفايل</th><th>السعر</th></tr><tr><td>POC، أكثر سعر تداولاً</td><td>{q['poc']:,.2f}</td></tr>"
          f"<tr><td>VAH، أعلى منطقة القيمة</td><td>{q['vah']:,.2f}</td></tr><tr><td>VAL، أدنى منطقة القيمة</td><td>{q['val']:,.2f}</td></tr></table>"
          f"<p>الإغلاق {where(q, c * rows[-1][6])}. {html.escape(VP_NOTE[s])}</p>") if q else ""
    body = "".join(f"<tr><td>{n}</td><td>{cell(lv[k][0], c, True)}</td><td>{cell(lv[k][1], c, True)}</td></tr>" for k, n, *_ in KINDS)
    title = f"{html.escape(name)} <bdi>({html.escape(sym)})</bdi>" if name and name != sym else f"<bdi>{html.escape(sym)}</bdi>"
    return (f'<section><h1>{title}</h1><p>آخر إغلاق {c:,.2f} {"ريال" if s else "دولار"} في <bdi dir=ltr>{rows[-1][0]}</bdi>. الأزرق صعود، والبرتقالي هبوط.</p>'
            f"<h2>يومي، <span class=wide>آخر سنة</span><span class=slim>آخر 6 أشهر</span></h2><p>أسعار معدلة للتوزيعات. متوسط 100 هو خط الخروج في خطة المضاربة. {vp}</p>{both(lambda n: daily(rows, n), 250, 125)}{vt}"
            f"<h2>أسبوعي مع المستويات</h2><p>أسعار فعلية. الخط المتصل شهري، والمتقطع أسبوعي.</p>{both(lambda n: weekly(rows, s, n), 156, 104)}"
            f"<table><tr><th>الإطار</th><th>أقرب مقاومة</th><th>أقرب دعم</th></tr>{body}</table></section>")


PAGE = """<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>@TITLE</title><style>
:root{color-scheme:light dark;--bg:#fff;--tx:#191919;--t2:#666;--gr:#e7e7e7;--u:#257de0;--n:#f47230;--m1:#6a4ce2;--m2:#008a17}@media(prefers-color-scheme:dark){:root{--bg:#191919;--tx:#efefef;--t2:#9c9c9c;--gr:#303030;--u:#338ced;--n:#e76624;--m1:#9887ef;--m2:#0aac23}}
body{margin:0;background:var(--bg);color:var(--tx);font:16px/1.7 "Noto Sans Arabic","Segoe UI",Tahoma,sans-serif}main{max-width:960px;margin:auto;padding:24px 16px}h1{font-size:24px;margin:0}h2{font-size:18px;margin:24px 0 0}p{color:var(--t2);margin:0 0 10px;font-size:14px}
.sc{overflow-x:auto}svg{display:block;width:100%;min-width:640px}text{font-size:14px;fill:var(--t2)}text.lb{fill:var(--tx)}text.tx{direction:ltr;text-anchor:middle}text.px{direction:ltr;text-anchor:end;font-size:13px}.gr{stroke:var(--gr);fill:none}.u{stroke:var(--u);fill:var(--u)}.n{stroke:var(--n);fill:var(--n)}.vol{fill:var(--t2);opacity:.45}
.vp{fill:var(--t2);opacity:.2}.vp.va{opacity:.42}.poc{stroke:var(--tx);stroke-width:1.6;stroke-dasharray:2 4;fill:none}
.lv,.ma,.tk{stroke:var(--tx);fill:none;stroke-width:1.8}.lv.w{stroke-dasharray:5 4;stroke-width:1.2}.tk{stroke-width:1}.ma{stroke-width:2;stroke-linejoin:round}.a100{stroke:var(--m1)}.a200{stroke:var(--m2)}
table{border-collapse:collapse;width:100%;font-size:14px;margin-top:8px}th,td{text-align:right;padding:7px 8px;border-bottom:1px solid var(--gr)}th{color:var(--t2);font-weight:500}
.slim{display:none}@media(max-width:600px){.wide{display:none}div.slim{display:block}span.slim{display:inline}svg{min-width:0}text{font-size:13px}text.px{font-size:12px}}</style></head><body><main>@BODY
<p style="margin-top:16px">@NOTE<br>الأسعار من Yahoo Finance. تحليل تعليمي وليس توصية مرخصة.</p></main></body></html>"""

SHOT = """const{chromium}=require('playwright');(async()=>{const b=await chromium.launch();for(const[w,s,f]of[[960,2,process.argv[2]],[430,3,process.argv[3]]]){const p=await b.newPage({viewport:{width:w,height:400},deviceScaleFactor:s});
await p.goto(process.argv[1]);await p.screenshot({path:f,fullPage:true});await p.close()}await b.close()})().catch(()=>process.exit(1))"""


def save(sym, rows, name, out):
    """يكتب chart-SYM.html، وصورة PNG إن توفر المتصفح. يعيد سطراً فيه المسارات."""
    os.makedirs(out, exist_ok=True)
    base = os.path.abspath(os.path.join(out, f"chart-{sym.upper().replace('.', '-').replace('^', '')}"))
    with open(base + ".html", "w", encoding="utf-8") as fh:
        fh.write(PAGE.replace("@TITLE", html.escape(f"شارت {name or sym}")).replace("@NOTE", NOTE).replace("@BODY", section(sym, rows, name)))
    pics = [base + ".png", base + "-mobile.png"]
    for p in pics:
        if os.path.exists(p):
            os.remove(p)                        # صورة تشغيل سابق لا تبقى كأنها حديثة
    try:
        subprocess.run(["node", "-e", SHOT, "file://" + urllib.parse.quote(base + ".html"), *pics], timeout=60, check=True, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        return f"📈 الشارت: {base}.html (لم تُنتج الصورة، فأرسل الصفحة)"
    return f"📈 الشارت: {pics[0]}\n📱 شارت الجوال: {pics[1]}\nوالصفحة التفاعلية: {base}.html"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("symbols", nargs="+")
    p.add_argument("--chart", action="store_true", help="صورة وصفحة لكل سهم")
    p.add_argument("--out", default=".", help="مجلد الشارت")
    p.add_argument("--name", help="اسم الشركة في عنوان الشارت، لسهم واحد")
    a = p.parse_args()
    print("| السهم | الإغلاق | مقاومة أسبوعية | مقاومة شهرية | دعم أسبوعي | دعم شهري |\n|---|---|---|---|---|---|")
    done, bad = [], 0
    for s in a.symbols:
        try:
            rows = fetch(s)
            lv, c = levels(rows, is_saudi(s)), rows[-1][4]
        except Exception as x:  # سهم واحد متعذر لا يوقف البقية
            bad += 1
            print(f"| {s} | تعذر: {x} | | | | |")
            continue
        print(f"| {s} | {c:,.2f} ({rows[-1][0]}) | " + " | ".join(cell(lv[k][i], c) for i in (0, 1) for k in "wm") + " |")
        done.append((s, rows))
    print("\n" + NOTE)
    for s, rows in done if a.chart else ():
        print(save(s, rows, (a.name if len(a.symbols) == 1 else None) or name_of(s), a.out))
    sys.exit(1 if bad == len(a.symbols) else 0)


if __name__ == "__main__":
    main()
