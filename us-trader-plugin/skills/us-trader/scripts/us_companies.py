#!/usr/bin/env python3
"""يختبر الاستراتيجيات الست على كل شركة وحدها، ويقيّم الاستراتيجيات والشركات.

  us_companies.py --csv-dir prices/ --out companies.csv      كل القائمة (نحو 4 دقائق على 4 أنوية)
  us_companies.py --csv-dir prices/ ADBE CAH                 شركات محددة

ملفات الأسعار من: us_backtest.py --save prices/
الحكم كما في trade_tool: «مدعومة» = 30 صفقة فأكثر، وربح في نصفي الفترة، وt لا تقل عن 2.64.
"""
import argparse
import csv
import datetime as dt
import os
import statistics as st
import sys
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import trade_tool as tt  # noqa: E402
import us_data as ud  # noqa: E402
import us_trader as ut  # noqa: E402


def one(job):
    s, name, sector, folder, cost, start = job
    try:
        rows = ud.daily(s, start, folder)
    except ud.SourceError as e:
        return {"s": s, "err": str(e)}
    if len(rows) < 1000:                        # أقل من 4 سنوات لا يكفي لنصفين
        return {"s": s, "err": f"{len(rows)} يوماً فقط"}
    r = tt.backtest(ut.bars(rows), cost, list(tt.STRATS))
    return {"s": s, "n": name, "g": sector, "hold": r["all"]["hold"], "span": r["all"]["span"],
            "r": {k: (r["all"][k], tt.verdict(r["all"][k], r["a"][k], r["b"][k])) for k in tt.STRATS}}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("symbols", nargs="*")
    p.add_argument("--csv-dir", required=True)
    p.add_argument("--out", help="ملف CSV بنتيجة كل شركة")
    p.add_argument("--start", default="2005-01-01")
    p.add_argument("--cost", type=float, default=0.20, help="تكلفة الجهة %%")
    a = p.parse_args()
    want = set(map(str.upper, a.symbols))
    jobs = [(*u, a.csv_dir, a.cost / 100, dt.date.fromisoformat(a.start)) for u in ud.universe() if not want or u[0] in want]
    with ProcessPoolExecutor() as ex:
        res = list(ex.map(one, jobs, chunksize=4))
    ok = [r for r in res if "err" not in r]
    if not ok:
        sys.exit("لا توجد شركة بتاريخ كافٍ.")
    print(f"# {len(ok)} شركة من {len(res)}، تكلفة الجهة {a.cost}%\n\n| الاستراتيجية | صفقات | الرابحة | متوسط الصفقة | وسيط العائد السنوي | تفوقت على الاحتفاظ | هبوط أقل من الاحتفاظ | مدعومة | رابحة غير مثبتة | خاسرة |\n" + "|---" * 10 + "|")
    for k in tt.STRATS:
        x = [r["r"][k] for r in ok]
        n = sum(z["n"] for z, _ in x)
        cnt = lambda v: sum(q[0] == v for _, q in x)
        print(f"| {tt.STRATS[k][0]} | {n:,} | {sum(z['win'] * z['n'] for z, _ in x) / n:.0%} | {sum(z['avg'] * z['n'] for z, _ in x) / n:+.2%} | {st.median(z['cagr'] for z, _ in x):+.1%} | "
              f"{sum(r['r'][k][0]['cagr'] > r['hold'][0] for r in ok)} | {sum(r['r'][k][0]['dd'] > r['hold'][1] for r in ok)} | {cnt('ok')} | {cnt('maybe')} | {cnt('lose')} |")
    print(f"| شراء واحتفاظ | | | | {st.median(r['hold'][0] for r in ok):+.1%} | | وسيط الهبوط {st.median(r['hold'][1] for r in ok):.0%} | | | |")
    tests, good = len(ok) * len(tt.STRATS), [(r, k) for r in ok for k in tt.STRATS if r["r"][k][1][0] == "ok"]
    # عتبة t تساوي احتمالاً يقارب 0.4% لكل اختبار بلا مهارة، فبعض «المدعوم» حظ متوقع
    luck = f" المتوقع بالحظ وحده نحو {tests * 0.0041:.0f}، وصعود السوق يرفع العدد لأن الشراء وحده رابح فيه." if tests >= 1000 else ""
    print(f"\nالاختبارات {tests:,}، و«المدعومة» {len(good)}.{luck}")
    good.sort(key=lambda z: -z[0]["r"][z[1]][0]["t"])
    if good:
        print("\n| الشركة | الاستراتيجية | صفقات | متوسط الصفقة | t | عائد سنوي | هبوط | الاحتفاظ | هبوطه |\n" + "|---" * 9 + "|")
        for r, k in good[:40]:
            z = r["r"][k][0]
            print(f"| {r['s']} {r['n']} | {ut.NAMES[k]} | {z['n']} | {z['avg']:+.2%} | {z['t']:.1f} | {z['cagr']:+.1%} | {z['dd']:.0%} | {r['hold'][0]:+.1%} | {r['hold'][1]:.0%} |")
    if a.out:
        with open(a.out, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["الرمز", "الشركة", "القطاع", "من", "إلى", "الاحتفاظ سنوياً %", "هبوط الاحتفاظ %"]
                       + [f"{ut.NAMES[k]}: {c}" for k in tt.STRATS for c in ("الحكم", "صفقات", "عائد سنوي %", "هبوط %", "t")])
            for r in sorted(ok, key=lambda r: r["s"]):
                w.writerow([r["s"], r["n"], r["g"], *r["span"], round(r["hold"][0] * 100, 1), round(r["hold"][1] * 100, 1)]
                           + [c for k in tt.STRATS for z, v in [r["r"][k]] for c in (v[1], z["n"], round(z["cagr"] * 100, 1), round(z["dd"] * 100, 1), round(z["t"], 2))])
        print(f"\nالملف: {a.out}")
    bad = [r for r in res if "err" in r]
    if bad:
        print(f"لم تُختبر {len(bad)}: " + "، ".join(f"{r['s']} ({r['err']})" for r in bad[:15]))


if __name__ == "__main__":
    main()
