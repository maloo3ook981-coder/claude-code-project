#!/usr/bin/env python3
"""أسعار تاسي الآن من Yahoo Finance، متأخرة نحو 15 دقيقة. يجلب السوق كله في ثوانٍ.

python3 live_prices.py                      ملخص السوق: الأكثر ارتفاعاً وهبوطاً
python3 live_prices.py 2222 1120 4190       أسهم محددة
python3 live_prices.py --csv now.csv        السوق كله في ملف

السعر أثناء الجلسة مؤقت: يصلح للمتابعة ومقارنة سعر الدخول، ولا تُبنى عليه إشارة إغلاق.
"""
import argparse
import csv
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request

URL = "https://query1.finance.yahoo.com/v8/finance/spark?range=1d&interval=5m&symbols="
LIST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets", "tasi_symbols.csv")
RIYADH = dt.timezone(dt.timedelta(hours=3))


def fetch(symbols):
    out = {}
    for i in range(0, len(symbols), 20):
        q = urllib.request.Request(URL + ",".join(s + ".SR" for s in symbols[i:i + 20]), headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(q, timeout=30) as r:
                data = json.load(r)
        except (urllib.error.URLError, ValueError, TimeoutError) as x:
            print(f"تعذر جلب مجموعة تبدأ بـ{symbols[i]}: {x}", file=sys.stderr)
            continue
        for k, v in data.items():
            bars = [(t, c) for t, c in zip(v.get("timestamp") or [], v.get("close") or []) if c]
            prev = v.get("previousClose") or v.get("chartPreviousClose")
            if bars and prev:
                # شموع 5 دقائق تقف عند 14:55 ولا تشمل مزاد الإغلاق، أما fulldayPrice فيشمله
                t, c = bars[-1][0], v.get("fulldayPrice") or bars[-1][1]
                out[k.replace(".SR", "")] = {"price": c, "prev": prev, "chg": (c / prev - 1) * 100,
                                             "time": dt.datetime.fromtimestamp(t, RIYADH)}
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("symbols", nargs="*")
    p.add_argument("--csv", help="احفظ كل النتائج في ملف")
    p.add_argument("--top", type=int, default=5)
    a = p.parse_args()
    with open(LIST, encoding="utf-8") as fh:
        names = {r["symbol"]: r["name"] for r in csv.DictReader(fh)}
    want = [s.upper().replace(".SR", "") for s in a.symbols] or list(names)
    got = fetch(want)
    if not got:
        sys.exit("لم يصل أي سعر. تحقق أن query1.finance.yahoo.com مسموح في بيئة الجلسة.")
    now = dt.datetime.now(RIYADH)
    last = max(v["time"] for v in got.values())
    is_open = last.date() == now.date() and now.weekday() in (6, 0, 1, 2, 3) and dt.time(10) <= now.time() < dt.time(15, 20)
    print(f"وقت الجلب {now:%Y-%m-%d %H:%M} بتوقيت الرياض. آخر صفقة في البيانات {last:%Y-%m-%d %H:%M}.")
    print("الجلسة لم تكتمل في البيانات: الأسعار مؤقتة وليست إغلاقاً." if is_open else f"الأسعار من جلسة {last:%Y-%m-%d}.")

    def table(keys):
        print("| الرمز | الشركة | السعر | التغير | إغلاق سابق | آخر صفقة |\n|---|---|---|---|---|---|")
        for s in keys:
            v = got[s]
            mark = " ⚠️ راجع: قد يكون إجراء رأس مال" if abs(v["chg"]) > 10.5 else ""
            when = f"{v['time']:%H:%M}" if v["time"].date() == last.date() else f"{v['time']:%Y-%m-%d} ⚠️ قديم"
            print(f"| {s} | {names.get(s, '')} | {v['price']:.2f} | {v['chg']:+.2f}%{mark} | {v['prev']:.2f} | {when} |")

    if a.symbols:
        table([s for s in want if s in got])
    else:
        cur = [s for s in got if got[s]["time"].date() == last.date()]
        up, down = sum(got[s]["chg"] > 0.005 for s in cur), sum(got[s]["chg"] < -0.005 for s in cur)
        print(f"وصل {len(got)} من {len(want)} شركة: ارتفع {up}، هبط {down}، بلا تغير {len(cur) - up - down}، بلا تداول اليوم {len(got) - len(cur)}.")
        order = sorted(cur, key=lambda s: -got[s]["chg"])
        print("\nالأكثر ارتفاعاً")
        table(order[:a.top])
        print("\nالأكثر هبوطاً")
        table(order[::-1][:a.top])
    miss = [s for s in want if s not in got]
    if miss:
        print(f"\nلم يصل سعر: {'، '.join(miss[:20])}")
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["symbol", "name", "price", "change_pct", "prev_close", "last_trade_riyadh", "fetched_riyadh"])
            w.writerows([s, names.get(s, ""), f"{v['price']:.2f}", f"{v['chg']:.2f}", f"{v['prev']:.2f}",
                         f"{v['time']:%Y-%m-%d %H:%M}", f"{now:%Y-%m-%d %H:%M}"] for s, v in sorted(got.items()))


if __name__ == "__main__":
    main()
