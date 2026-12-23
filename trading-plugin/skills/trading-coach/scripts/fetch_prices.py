#!/usr/bin/env python3
"""يجلب الأسعار اليومية من Yahoo Finance ويحفظ ملف CSV معدلاً لكل سهم، ثم ينظف أخطاء السوق السعودي.

python3 fetch_prices.py 2222 1120 4190 --out prices/
python3 fetch_prices.py AAPL --out prices/ --start 2010-01-01

الرمز من أربعة أرقام يُعامل سعودياً. الأسعار معدلة للتوزيعات والتقسيم، فآخر سعر صحيح والقديمة أقل من المعلن.
جلسة اليوم لا تُحفظ قبل إغلاقها. لسعر اللحظة استخدم live_prices.py.
"""
import argparse
import csv
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}?period1=0&period2={}&interval=1d&events=div%2Csplit"
LIMIT = 0.112  # حد التذبذب 10% مع هامش صغير
EVENT = 0.22   # تغير لا يمكن أن يحدث في جلسة عادية: زيادة أو تخفيض رأس مال غير معدل

# كميات التداول السعودية في هذا المصدر تالفة في هذه الفترة (جزء من الألف من الواقع). الأسعار سليمة.
BAD_VOLUME = (dt.date(2023, 3, 1), dt.date(2023, 6, 18))


def fetch(sym):
    q = urllib.request.Request(URL.format(urllib.parse.quote(sym), int(time.time())), headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(q, timeout=30) as r:
        res = json.load(r)["chart"]["result"][0]
    if "timestamp" not in res:
        return []
    k, adj = res["indicators"]["quote"][0], res["indicators"]["adjclose"][0]["adjclose"]
    off = res["meta"].get("gmtoffset", 0)
    rows = {}
    # بعد منتصف الليل يعيد المصدر إغلاق آخر جلسة فارغاً مع بقاء كميتها، ويبقى سعر الإغلاق في meta بتاريخه
    last, done, local = len(res["timestamp"]) - 1, res["meta"], lambda t: dt.datetime.fromtimestamp(t + off, dt.timezone.utc).date()
    for i, t in enumerate(res["timestamp"]):
        c, a = k["close"][i], adj[i]
        if i == last and not c and k["volume"][i] and done.get("regularMarketPrice") and local(done.get("regularMarketTime", 0)) == local(t):
            c = a = done["regularMarketPrice"]
        if not c or not a or c <= 0 or a <= 0:
            continue
        day = dt.datetime.fromtimestamp(t + off, dt.timezone.utc).date()
        f = a / c
        rows[day] = [day, *((k[x][i] or c) * f for x in ("open", "high", "low")), a, (k["volume"][i] or 0) / f]
    days = sorted(rows)
    # أثناء الجلسة تكون قراءة اليوم سعراً مؤقتاً وليست إغلاقاً. البيانات متأخرة 15 دقيقة، فننتظر 20 بعد الإغلاق.
    end = res["meta"].get("currentTradingPeriod", {}).get("regular", {}).get("end")
    if days and end and time.time() < end + 1200:
        if days[-1] == dt.datetime.fromtimestamp(end + off, dt.timezone.utc).date():
            days.pop()
    return [rows[d] for d in days]


def clean_saudi(rows):
    """يحذف قراءة يوم واحد خاطئة، ويحيّد القفزات المستحيلة بجعل عائد يومها صفراً."""
    out, dropped, events = [], 0, []
    for i, r in enumerate(rows):
        if out and i + 1 < len(rows):
            p, nx = out[-1][4], rows[i + 1][4]
            x, back = r[4] / p - 1, nx / r[4] - 1
            if abs(x) > LIMIT and abs(back) > LIMIT and x * back < 0 and abs(nx / p - 1) < 0.15:
                dropped += 1
                continue
        out.append(r)
    f = 1.0
    for i in range(len(out) - 1, -1, -1):
        raw = out[i][4]
        out[i] = [out[i][0], *(x * f for x in out[i][1:5]), out[i][5] / f]
        # أول أيام الإدراج حدودها أوسع، والانقطاع الطويل قد يكون تعليقاً حقيقياً
        if i >= 4 and abs(raw / out[i - 1][4] - 1) > EVENT and (out[i][0] - out[i - 1][0]).days < 10:
            events.append(f"{out[i][0]} ({raw / out[i - 1][4] - 1:+.0%})")
            f *= raw / out[i - 1][4]
    return out, dropped, events


def prices(s, start):
    """صفوف نظيفة لرمز واحد، وملاحظة بما عُدّل."""
    saudi = (s.isdigit() and len(s) == 4) or s.upper().endswith(".SR")
    rows, note = [r for r in fetch(s + ".SR" if s.isdigit() and len(s) == 4 else s) if r[0] >= start], ""
    if saudi and rows:
        rows, dropped, events = clean_saudi(rows)
        rows = [r[:5] + [0.0] if BAD_VOLUME[0] <= r[0] <= BAD_VOLUME[1] else r for r in rows]
        note = (f"، حُذفت {dropped} قراءة خاطئة" if dropped else "") + (
            f"، حُيّدت قفزات: {'، '.join(events)}" if events else "")
    return rows, note


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("symbols", nargs="+")
    p.add_argument("--out", default="prices")
    p.add_argument("--start", default="2014-01-01", help="بيانات تاسي قبل 2014 في هذا المصدر فيها أخطاء كثيرة")
    a = p.parse_args()
    start = dt.date.fromisoformat(a.start)
    os.makedirs(a.out, exist_ok=True)
    bad = 0
    for n, s in enumerate(a.symbols):
        if n:
            time.sleep(0.3)
        try:
            rows, note = prices(s, start)
        except (urllib.error.URLError, KeyError, TypeError, IndexError, ValueError, TimeoutError) as x:
            print(f"{s}: تعذر الجلب ({x})", file=sys.stderr)
            bad += 1
            continue
        if not rows:
            print(f"{s}: لا توجد بيانات", file=sys.stderr)
            bad += 1
            continue
        path = os.path.join(a.out, s.replace(".SR", "").replace("^", "") + ".csv")
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["Date", "Open", "High", "Low", "Close", "Volume"])
            w.writerows([r[0], *(f"{x:.6g}" for x in r[1:5]), f"{r[5]:.0f}"] for r in rows)
        print(f"{s}: {len(rows)} يوماً، {rows[0][0]} إلى {rows[-1][0]}، آخر إغلاق {rows[-1][4]:.2f}{note}")
    sys.exit(1 if bad == len(a.symbols) else 0)


if __name__ == "__main__":
    main()
