#!/usr/bin/env python3
"""ملخص الجلسة الأمريكية بعد الإغلاق: المؤشرات، الاتساع، القطاعات، أكبر التحركات، المواعيد، والسجل الورقي،
ومعها مرشحو المضاربة بأهدافهم ومرشحو الاستثمار من us-filter بأسعارهم. نحو 4 إلى 6 دقائق، وملخص السوق يُطبع أولاً.

  us_daily.py --html daily.html                    آخر جلسة مكتملة
  us_daily.py --today --html daily.html            للتشغيل المجدول: يتوقف إن لم تكن اليوم جلسة أو لم يصل إغلاقها
  us_daily.py --log us-trader-log                  ومعه حالة الصفقات الورقية
  us_daily.py --sah ... --sah-month 2027-01        عوائد «صح» أحدث من assets/sah.json
  us_daily.py --no-filter                          السوق والمضاربة وحدهما، في أقل من دقيقة

رموز الخروج: 0 تم، 3 لم يصل الإغلاق بعد فأعد المحاولة، 4 لا جلسة اليوم.
"""
import argparse
import datetime as dt
import html
import os
import statistics as st
import sys
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import us_data as ud  # noqa: E402
import us_log as ul  # noqa: E402
import us_picks as up  # noqa: E402
import us_trader as ut  # noqa: E402

INDEX = (("SPY", "S&P 500 (SPY)"), ("QQQ", "ناسداك 100 (QQQ)"), ("DIA", "داو جونز (DIA)"), ("IWM", "الشركات الصغيرة (IWM)"),
         ("RSP", "متساوي الأوزان (RSP)"), ("SPUS", "المتوافق SPUS"), ("HLAL", "المتوافق HLAL"))
MACRO = (("^VIX", "مؤشر الخوف VIX"), ("^TNX", "عائد السندات 10 سنوات %"), ("GC=F", "الذهب"), ("BZ=F", "نفط برنت"))
P = lambda x, n=1: "–" if x is None else f"{x:+.{n}%}".replace("-", "−")


def line(job):
    sym, name, day, folder = job
    try:
        r = [x for x in ud.daily(sym, day - dt.timedelta(days=500), folder) if x[0] <= day]
    except ud.SourceError as e:
        return {"n": name, "err": str(e)}
    if len(r) < 6 or r[-1][0] != day:           # سطر من يوم آخر يُقرأ خطأً على أنه إغلاق اليوم
        return {"n": name, "err": f"آخر سعر {r[-1][0] if r else 'غير متاح'}"}
    c = [x[4] for x in r]
    return {"n": name, "s": sym, "c": c[-1], "p": c[-1] / c[-2] - 1, "w": c[-1] / c[-6] - 1, "gap": c[-1] / (sum(c[-200:]) / 200) - 1 if len(c) >= 200 else None,
            "hi": c[-1] / max(c[-252:]) - 1}


def collect(a):
    res = ut.survey(a.csv_dir, a.fresh)
    m = ut.market(res)
    if not m:
        ut.show_market(None, res, [])
        sys.exit(3)
    day = dt.date.fromisoformat(m["d"])
    if day < ud.last_session() and not a.csv_dir:
        print(f"إغلاق {ud.last_session()} لم يصل بعد من المصدر، والمتاح {day}. أعد المحاولة لاحقاً.")
        if a.today:
            sys.exit(3)
    R = [r for r in res if "q" in r and r["q"]["d"] == m["d"]]
    with ThreadPoolExecutor(4) as ex:
        L = list(ex.map(line, [(s, n, day, a.csv_dir) for s, n in INDEX + MACRO]))
    pool, ready, held, strong, good = ut.picks(res, m, a)
    med = lambda x: st.median(x) if x else None
    sec = {}
    for r in R:
        sec.setdefault(r["g"], []).append(r)
    S = sorted(((g, len(x), med([r["q"]["p"] for r in x]), med([r["x"]["w"] for r in x]), med([r["q"]["m3"] for r in x if r["q"]["m3"] is not None]),
                 sum(bool(r["q"]["up"]) for r in x) / len(x)) for g, x in sec.items() if len(x) >= 5), key=lambda z: -z[2])
    mv = sorted(R, key=lambda r: -r["q"]["p"])
    vol = sorted((r for r in R if r["x"]["rv"]), key=lambda r: -r["x"]["rv"])
    return {"m": m, "day": day, "R": R, "idx": L[:len(INDEX)], "mac": L[len(INDEX):], "sec": S, "up": mv[:7], "dn": mv[::-1][:7], "vol": vol[:7], "big": sorted(R, key=lambda r: -r["q"]["val"])[:10],
            "adv": sum(r["q"]["p"] > 0 for r in R), "dec": sum(r["q"]["p"] < 0 for r in R), "hi": [r["s"] for r in R if r["x"]["hi"]], "lo": [r["s"] for r in R if r["x"]["lo"]],
            "med": med([r["q"]["p"] for r in R]), "ready": ready, "held": held, "strong": strong, "good": good,
            "sup": [r for r in pool if good and r["x"]["sup"] and not r.get("near")], "lost": [r for r in res if "err" in r],
            "filled": ut.filled_note(res) if any(r.get("filled") for r in res) else ""}


def headline(z):
    """جملة من الأرقام وحدها. الأسباب من الأخبار يضيفها Claude بمصدرها، ولا تُستنتج من السعر."""
    spy = next((x for x in z["idx"] if x.get("s") == "SPY"), None)
    k = z["adv"] / max(z["adv"] + z["dec"], 1)
    move = "" if not spy else f"S&P 500 {'ارتفع' if spy['p'] > 0 else 'انخفض'} {abs(spy['p']):.2%}. "
    wide = "الصعود واسع" if k >= .65 else "الهبوط واسع" if k <= .35 else "السوق منقسم"
    odd = " والمؤشر يخالف أغلب الأسهم." if spy and (spy["p"] > 0) != (z["med"] > 0) and abs(spy["p"]) > .001 else ""
    return f"{move}{wide}: {z['adv']} سهماً صاعداً مقابل {z['dec']} هابطاً.{odd}"


def paper(folder):
    """سطور السجل الورقي، أو None إن لم يبدأ."""
    if not folder or not os.path.exists(os.path.join(folder, "days.csv")):
        return None
    tr, days = ul.read(folder, "trades.csv"), ul.read(folder, "days.csv")
    out = []
    for v, n in ul.VERS.items():
        t = [r for r in tr if r["version"] == v]
        op = [r for r in t if r["status"] == "مفتوحة"]
        _, closed = ul.passed(folder, v)
        eq = ul.read(folder, "equity.csv")
        out.append([n, str(len(op)), f"{closed} من {ul.GOAL['trades']}", P(float(eq[-1][v]), 2) if eq else "–", P(float(eq[-1]["SPY"]), 2) if eq else "–",
                    "، ".join(r["symbol"] for r in op if r["leaving"] == "1") or "–"])
    return days[-1]["date"], out


def tables(z, a):
    """(عنوان، رؤوس، صفوف) لكل قسم. منها النص والصفحة معاً حتى لا يختلفا."""
    T, num = [], lambda x: f"{x:,.2f}"
    bp = lambda x, k: f"{(x['c'] - x['c'] / (1 + x[k])) * 100:+.0f} نقطة أساس".replace("-", "−")   # تغير العائد يُقاس بالنقاط لا بالنسبة
    ix = lambda L: [[x["n"], "تعذر: " + x["err"], "", "", "", ""] if "err" in x else [x["n"], num(x["c"]), *((bp(x, "p"), bp(x, "w")) if x["s"] == "^TNX" else (P(x["p"], 2), P(x["w"]))), P(x["gap"]), P(x["hi"])] for x in L]
    T.append(("المؤشرات", ["المؤشر", "الإغلاق", "اليوم", "أسبوع", "عن متوسط 200", "عن قمة سنة"], ix(z["idx"])))
    T.append(("مؤثرات أخرى", ["", "الإغلاق", "اليوم", "أسبوع", "عن متوسط 200", "عن قمة سنة"], ix(z["mac"])))
    m = z["m"]
    show = lambda x: f"{len(x)}" + (f" ({'، '.join(x[:8])}{'…' if len(x) > 8 else ''})" if x else "")
    T.append(("اتساع السوق", ["المقياس", "القيمة"], [
        ["حالة السوق للمضاربة", ("مناسبة" if z["good"] else "غير مناسبة") + (" بهامش ضيق" if abs(m["up"] - ut.BREADTH) < .05 else "")],
        ["فوق متوسط 200", f"{m['up']:.0%} (الجلسة السابقة {m['up1']:.0%}، والمطلوب أكثر من 50%)"], ["حركة الأسهم", f"{z['adv']} صاعداً، {z['dec']} هابطاً"],
        ["وسيط تغير السهم", P(z["med"], 2)], ["قمة سنة جديدة", show(z["hi"])], ["قاع سنة جديد", show(z["lo"])]]))
    T.append(("القطاعات (وسيط الأسهم)", ["القطاع", "اليوم", "أسبوع", "3 أشهر", "فوق متوسط 200"], [[g, P(p, 2), P(w), P(q), f"{u:.0%}"] for g, _, p, w, q, u in z["sec"]]))
    rv = lambda r: f"{r['x']['rv']:.1f}x" if r["x"]["rv"] else "–"
    mv = lambda L: [[f"{r['s']} {r['n']}", r["g"], num(r["q"]["c"]), P(r["q"]["p"]), rv(r)] for r in L]
    h = ["السهم", "القطاع", "الإغلاق $", "اليوم", "الحجم مقابل متوسطه"]
    T += [("الأسهم القيادية (الأعلى تداولاً بالدولار)", h, mv(z["big"])), ("الأكثر ارتفاعاً", h, mv(z["up"])), ("الأكثر انخفاضاً", h, mv(z["dn"])), ("أعلى حجم غير معتاد", h, mv(z["vol"]))]
    ev = ud.macro(14, z["day"] + dt.timedelta(1))
    ev = sorted(ev + [(d, "السوق الأمريكي مغلق (عطلة)") for d in ud.HOLIDAYS if 0 < (dt.date.fromisoformat(d) - z["day"]).days <= 14])
    k = ud.clock()
    T.append(("ما بعد هذه الجلسة", ["الموعد", "الحدث"], [[f"{k['open']:%Y-%m-%d}", f"الجلسة القادمة {k['open']:%H:%M} إلى {k['close']:%H:%M} بتوقيت الرياض" + (" (إغلاق مبكر)" if k["early"] else "")]] + [list(e) for e in ev]))
    pp = paper(a.log)
    if pp:
        T.append((f"السجل الورقي حتى {pp[0]}", ["المسار", "مفتوحة", "مغلقة", "أثرها على رأس المال", "SPY", "تخرج عند الافتتاح القادم"], pp[1]))
    return T


def notes(z):
    N = []
    if z["held"]:
        N.append("إشارات أوقفتها نتائج قريبة: " + "، ".join(f"{r['s']} ({r['ed']})" for r in z["held"]))
    if not z["good"]:
        N.append("حالة السوق لا تسمح بالدخول، فلا إشارات جديدة.")
    if z["strong"]:
        N.append("أقوى قائمة الانتظار: " + "، ".join(r["s"] for r in z["strong"][:12]))
    if z["filled"]:
        N.append(z["filled"])
    if z["lost"]:
        N.append(f"لم تدخل في الحساب {len(z['lost'])}: " + "، ".join(r["s"] for r in z["lost"][:6]))
    return N + ["إشارات المضاربة لم تثبت ربحاً في الاختبار التاريخي، فهي ورقية. النسب الشرعية محسوبة من القوائم وليست حكماً شرعياً. قطاع المالية مستبعد.", "تحليل تعليمي وليس توصية مرخصة. المصدر Yahoo Finance وStockAnalysis."]


def page(z, T, N):
    e, W = html.escape, max([abs(x[2]) for x in z["sec"]] + [.001])

    def cell(c):
        cls = ' class="up"' if c[:1] == "+" and c.endswith("%") else ' class="dn"' if c[:1] == "−" and c.endswith("%") else ""
        return f"<td{cls}><bdi>{e(c)}</bdi></td>"
    tile = "".join(f'<div class="tile"><span>{e(x["n"])}</span><b>{x["c"]:,.2f}</b><bdi dir="ltr" class="{"up" if x["p"] > 0 else "dn"}">{P(x["p"], 2)}</bdi></div>'
                   for x in z["idx"][:4] + z["mac"][:1] if "c" in x)
    bars = "".join(f'<div>{e(g)}</div><div class="bt"><i></i><b class="{"neg" if p < 0 else "pos"}" style="width:{abs(p) / W * 34:.1f}%"></b>'
                   f'<span class="{"neg" if p < 0 else "pos"}" style="--w:{abs(p) / W * 34:.1f}%">{P(p, 2)}</span></div>' for g, _, p, *_ in z["sec"])
    out = []
    for title, h, rows in T:
        t = "<tr>" + "".join(f"<th>{e(x)}</th>" for x in h) + "</tr>" + "".join("<tr>" + "".join(map(cell, r)) + "</tr>" for r in rows)
        out.append(f"<h2>{e(title)}</h2>" + (f'<div class="card bars">{bars}</div>' if title.startswith("القطاعات") else "")
                   + (f'<div class="card"><table>{t}</table></div>' if rows else '<div class="card">لا يوجد. القائمة الفارغة نتيجة صحيحة.</div>'))
    css = ut.SCAN[ut.SCAN.index("<style>"):ut.SCAN.index("</style>")] + "\nh1{line-height:1.4}.bars{margin-bottom:12px}.tile .up,.tile .dn{font-size:15px;margin-inline-start:8px}.up{color:#17703a}.dn{color:#b3261e}td{white-space:normal}td:first-child,th:first-child{position:sticky;right:0;background:var(--sf);z-index:1}@media(max-width:600px){td:first-child{max-width:110px}}@media(prefers-color-scheme:dark){.up{color:#5fcf86}.dn{color:#ff8a80}}</style>"
    return (f'<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ملخص السوق الأمريكي {z["day"]}</title>{css}'
            f'</head><body><main><h1>ملخص السوق الأمريكي، جلسة {z["day"]}</h1><div class="op">{e(headline(z))}</div><div class="tiles">{tile}</div>{"".join(out)}'
            + "".join(f'<p class="sub">{e(x)}</p>' for x in N) + "</main></body></html>")


def show(T):
    for title, h, rows in T:
        print(f"\n## {title}")
        print("| " + " | ".join(h) + " |\n" + "|---" * len(h) + "|\n" + "\n".join("| " + " | ".join(r) + " |" for r in rows) if rows else "لا يوجد.")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--html")
    p.add_argument("--today", action="store_true", help="للتشغيل المجدول: اليوم جلسة وإغلاقها وصل، وإلا توقف")
    p.add_argument("--log", default=os.environ.get("US_LOG_DIR", "us-trader-log"), help="مجلد السجل الأمامي إن وُجد")
    p.add_argument("--csv-dir")
    p.add_argument("--fresh", action="store_true")
    p.add_argument("--financials", action="store_true", help="أدخل قطاع المالية في الإشارات")
    p.add_argument("--sah", help="آخر 6 عوائد شهرية لصكوك صح. دونه يُقرأ assets/sah.json")
    p.add_argument("--sah-month")
    p.add_argument("--year", type=int, default=2027)
    p.add_argument("--no-filter", action="store_true", help="دون us-filter")
    p.set_defaults(shariah=None, audit=None, related=None)
    a = p.parse_args()
    if a.today:
        now = dt.datetime.now(ud.NY).date()
        if not ud.is_session(now):
            print(f"لا جلسة أمريكية اليوم {now}.")
            sys.exit(4)
        if ud.last_session() != now:
            print("الجلسة لم تنته بعد، أو لم تمض 20 دقيقة على الإغلاق.")
            sys.exit(3)
    z = collect(a)
    T, N = tables(z, a), notes(z)
    print(f"# ملخص السوق الأمريكي، جلسة {z['day']}\n**{headline(z)}**")
    show(T)
    print("\n" + "\n".join("- " + x for x in N[:-2]), flush=True)       # السوق أولاً، فالغربلة بعده تستغرق دقائق
    T2, N2 = up.tables(z, a)
    show(T2)
    print("\n" + "\n".join("- " + x for x in N2 + N[-2:]))
    T, N = T[:3] + T2 + T[3:], N2 + N
    if a.html:
        with open(a.html, "w", encoding="utf-8") as fh:
            fh.write(page(z, T, N))
        print(f"\nالصفحة: {a.html}")


if __name__ == "__main__":
    try:
        main()
    except ud.SourceError as err:
        sys.exit(f"تعذر المصدر: {err}")
