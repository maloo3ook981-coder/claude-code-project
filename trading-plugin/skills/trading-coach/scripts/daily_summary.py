#!/usr/bin/env python3
"""ملخص جلسة تاسي بعد الإغلاق: المؤشر، المرتفع والهابط، وأسهم المتابعة.

python3 daily_summary.py --watch 2222 1120:95.5     # الرقم بعد النقطتين سعر مستهدف، وهو اختياري

يطبع «لا جلسة اليوم» إن كان السوق مغلقاً، و«غير مكتمل» إن لم يصل مزاد الإغلاق بعد (المصدر متأخر نحو 15 دقيقة).
"""
import argparse
import csv
import datetime as dt
import json
import os
import sys
import time
import urllib.request

LIST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets", "tasi_symbols.csv")
BASE = "https://query1.finance.yahoo.com/v8/finance/"
RIYADH = dt.timezone(dt.timedelta(hours=3))


def get(path):
    err = None
    for _ in range(3):
        try:
            return json.load(urllib.request.urlopen(urllib.request.Request(BASE + path, headers={"User-Agent": "Mozilla/5.0"}), timeout=30))
        except Exception as x:  # أي سبب للفشل يُطبع ويظهر في الملخص
            err = x
            time.sleep(5)
    print("تعذر الجلب:", err)
    return {}


def when(t):
    return dt.datetime.fromtimestamp(t, RIYADH)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--watch", nargs="*", default=[], metavar="رمز[:سعر]")
    watch = {s: float(x) if x else None for s, _, x in (w.partition(":") for w in p.parse_args().watch)}
    with open(LIST, encoding="utf-8-sig", newline="") as fh:
        names = {r["symbol"]: r["name"].strip() for r in csv.DictReader(fh)}
    syms, quote = list(names), {}  # الرمز: (السعر، التغير %، التاريخ)
    for i in range(0, len(syms), 20):
        for s, v in get("spark?range=5d&interval=1d&symbols=" + ",".join(x + ".SR" for x in syms[i:i + 20])).items():
            b = [(t, c) for t, c in zip(v.get("timestamp") or [], v.get("close") or []) if c]
            if len(b) > 1:
                quote[s[:4]] = (b[-1][1], (b[-1][1] / b[-2][1] - 1) * 100, when(b[-1][0]).date())
    hist = {}
    for s in watch or ["2222"]:  # أرامكو لمعرفة وقت آخر صفقة إن لم توجد أسهم متابعة
        try:
            hist[s] = get(f"chart/{s}.SR?range=3mo&interval=1d")["chart"]["result"][0]
        except (KeyError, TypeError, IndexError):
            pass
    now = dt.datetime.now(RIYADH)
    print("وقت الجلب", now.strftime("%Y-%m-%d %H:%M"))
    if not quote:
        sys.exit("لا توجد أسعار")
    last = max(q[2] for q in quote.values())
    if last != now.date():
        sys.exit(f"لا جلسة اليوم. آخر جلسة في البيانات: {last}")
    lt = max((when(h["meta"]["regularMarketTime"]) for h in hist.values()), default=None)
    print("آخر صفقة", lt and lt.strftime("%Y-%m-%d %H:%M"))
    if not lt or lt.time() < dt.time(15, 0):
        print("غير مكتمل: مزاد الإغلاق لم يصل بعد، الأسعار مؤقتة")
    try:
        m = get("chart/%5ETASI.SR?range=1d&interval=5m")["chart"]["result"][0]["meta"]
        prev = m.get("previousClose") or m["chartPreviousClose"]
        x = m["regularMarketPrice"]
        print(f"تاسي {x:.2f} ({(x / prev - 1) * 100:+.2f}%) {when(m['regularMarketTime']):%Y-%m-%d %H:%M}")
    except (KeyError, TypeError, IndexError) as e:
        print("المؤشر غير متاح", e)
    today = [s for s in quote if quote[s][2] == last]
    c = sorted(quote[s][1] for s in today)
    print(f"وصل {len(quote)} من {len(names)} | ارتفع {sum(x > .005 for x in c)} | هبط {sum(x < -.005 for x in c)} | "
          f"بلا تغير {sum(abs(x) <= .005 for x in c)} | وسيط التغير {c[len(c) // 2]:.2f}%")

    def line(s):
        q = quote[s]
        return f"{s} {names.get(s, s)}: {q[0]:.2f} ({q[1]:+.2f}%)" + (" راجع إجراء رأس مال" if abs(q[1]) > 10.5 else "")

    order = sorted(today, key=lambda s: -quote[s][1])
    print("الأكثر ارتفاعاً:", *map(line, order[:5]), sep="\n")
    print("الأكثر هبوطاً:", *map(line, order[::-1][:5]), sep="\n")
    if watch:
        print("المتابعة:")
    for s, target in watch.items():
        if s not in quote:
            print(s, names.get(s, s), "لم يصل سعر")
            continue
        x = [y for y in hist[s]["indicators"]["quote"][0]["close"] if y] if s in hist else []
        print(line(s) + (f" | 3 أشهر {(quote[s][0] / x[0] - 1) * 100:+.1f}%" if x else "")
              + (f" | السعر المستهدف {target}" if target else "") + ("" if quote[s][2] == last else " | بلا تداول اليوم"))


if __name__ == "__main__":
    main()
