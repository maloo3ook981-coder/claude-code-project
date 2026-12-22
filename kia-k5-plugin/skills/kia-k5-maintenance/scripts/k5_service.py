#!/usr/bin/env python3
"""Kia K5 (DL3, Middle East) service planner. Intervals: Kia owner's manuals. Prices: Kia KSA list, June 2025."""
import argparse
import sys
from datetime import date

STEP = 5000
# SAR: oil & filter, 10/30/50/70/90k, 20/60/100k, 40/80k
PRICES = {"2.0": (298, 614, 1281, 1301), "2.5": (428, 744, 1214, 1235), "hev": (428, 744, 1236, 1526)}
OIL = {
    "2.0": "4.0 لتر، 0W-30 (API SN وACEA C2) أو 5W-30 (ACEA A5/B5)",
    "2.5": "5.8 لتر، 0W-30 تخليقي كامل (API SN PLUS/SP أو GF-6 أو ACEA C2)",
    "hev": "4.3 لتر، 0W-30 (API SN PLUS/SP أو GF-6) أو 5W-30 (ACEA A5/B5)",
}


def items(engine, year, severe):
    """(name, first_km, repeat_km, months or None)"""
    new_manual = engine == "hev" or year >= 2025
    out = [
        ("تغيير زيت المكينة والفلتر", *((5000, 5000, 6) if severe else (10000, 10000, 12))),
        ("تدوير الكفرات وفحص الفحمات", 10000, 10000, None),
        ("فلتر هواء المكينة" + (" (أبكر مع الغبار)" if severe else ""), 15000, 15000, 12),
        ("فلتر المكيف" + (" (أبكر مع الغبار)" if severe else ""), 15000, 15000, 12),
        ("تغيير زيت الفرامل", 45000, 45000, 36),
        ("تغيير فلتر هواء خزان البنزين", 60000, 60000, 48),
        ("تغيير البواجي" + (" (أبكر في الشاق)" if severe else ""), 150000, 150000, None),
        ("تغيير ماء الرديتر" + (" والإنفرتر" if engine == "hev" else ""),
         *((180000, 30000, 120) if new_manual else (200000, 40000, 120))),
    ]
    if engine != "2.0":
        out.append(("منظف البنزين المعتمد", 10000, 10000, 12))
    if severe:
        out.append(("تغيير زيت القير SP4M-1", 90000, 90000, None))
    if engine == "hev":
        out.append(("تغيير سير HSG", *((50000, 50000, 24) if severe else (100000, 100000, 48))))
    else:
        out.append(("فحص سيور المكينة", 30000, 30000, 24))
    return out


def is_due(first, repeat, km):
    return km >= first and (km - first) % repeat == 0


def next_due(first, repeat, km):
    """First due odometer strictly after km."""
    return first if km < first else first + ((km - first) // repeat + 1) * repeat


def price(engine, km):
    oil, small, medium, large = PRICES[engine]
    if km % 10000:
        return oil
    # The published list stops at 100,000 km; later visits assume the same 20/40k pattern.
    n = km // 10000
    if n % 2:
        return small
    return large if n % 4 == 0 else medium


def stops(start, end, severe):
    step = STEP if severe else 10000
    return range((start // step + 1) * step, end + 1, step)


def add_months(d, months):
    y, m = divmod(d.year * 12 + d.month - 1 + months, 12)
    for day in (d.day, 30, 29, 28):
        try:
            return date(y, m + 1, day)
        except ValueError:
            continue


def cmd_due(a, severe):
    if a.last_oil_km is not None and a.last_oil_km > a.km:
        raise ValueError("عداد آخر تغيير زيت أكبر من العداد الحالي")
    today = a.today or date.today()
    if a.last_oil_date and a.last_oil_date > today:
        raise ValueError("تاريخ آخر تغيير زيت في المستقبل")
    print(f"زيت محركك: {OIL[a.engine]}\n")
    every, months = (5000, 6) if severe else (10000, 12)
    if a.last_oil_km is not None:
        left = a.last_oil_km + every - a.km
        print("الزيت بالمسافة: " + (f"متأخر {-left:,} كم" if left < 0 else f"باقي {left:,} كم") +
              f" (عند {a.last_oil_km + every:,} كم)")
    if a.last_oil_date:
        when = add_months(a.last_oil_date, months)
        days = (when - today).days
        print("الزيت بالزمن: " + (f"متأخر {-days} يومًا" if days < 0 else f"باقي {days} يومًا") + f" ({when})")
    if a.last_oil_km is not None or a.last_oil_date:
        print("المعتمد: الأسبق من المسافة أو الزمن.\n")
    print("| البند | آخر موعد حسب العداد | الموعد القادم | باقي (كم) | أو كل |\n|---|---|---|---|---|")
    rows = []
    for name, first, repeat, mon in items(a.engine, a.year, severe):
        if name.startswith("تغيير زيت المكينة") and a.last_oil_km is not None:
            continue
        nxt = next_due(first, repeat, a.km)
        prev = nxt - repeat if nxt > first else None
        rows.append((nxt, name, prev, mon, first))
    for nxt, name, prev, mon, _ in sorted(rows):
        print(f"| {name} | {f'{prev:,} (تأكد أنه نُفّذ)' if prev else '—'} | {nxt:,} | {nxt - a.km:,} | "
              f"{f'{mon} شهرًا' if mon else '—'} |")


def cmd_plan(a, severe):
    print("| العداد (كم) | الأعمال | سعر الوكالة (ريال) |\n|---|---|---|")
    total = 0
    grid = sorted(set(stops(a.from_km, a.to_km, severe)) | set(
        k for _, f, r, _ in items(a.engine, a.year, severe) for k in range(f, a.to_km + 1, r) if k > a.from_km))
    visits = set(stops(a.from_km, a.to_km, severe))
    for km in grid:
        work = [n for n, f, r, _ in items(a.engine, a.year, severe) if is_due(f, r, km)]
        cost = price(a.engine, km) if km in visits else None
        total += cost or 0
        print(f"| {km:,} | {'، '.join(work)} | {f'{cost:,}' if cost else 'غير مسعّرة'} |")
    print(f"\nالمجموع التقديري: {total:,} ريال")


def cmd_cost(a, severe):
    print("| المحرك | الزيارات | المجموع (ريال) | لكل 1,000 كم |\n|---|---|---|---|")
    for e in ([a.engine] if a.engine else PRICES):
        v = list(stops(a.from_km, a.to_km, severe))
        t = sum(price(e, k) for k in v)
        print(f"| {e} | {len(v)} | {t:,} | {t / (a.to_km - a.from_km) * 1000:,.0f} |")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    s = p.add_subparsers(dest="cmd", required=True)
    for name in ("due", "plan", "cost"):
        q = s.add_parser(name)
        q.add_argument("--engine", choices=PRICES, required=name != "cost")
        q.add_argument("--normal", action="store_true", help="normal schedule (default: severe)")
        if name != "cost":
            q.add_argument("--year", type=int, required=True)
        if name == "due":
            q.add_argument("--km", type=int, required=True)
            q.add_argument("--last-oil-km", type=int)
            q.add_argument("--last-oil-date", type=date.fromisoformat, help="YYYY-MM-DD")
            q.add_argument("--today", type=date.fromisoformat, help=argparse.SUPPRESS)
        else:
            q.add_argument("--from-km", type=int, required=True)
            q.add_argument("--to-km", type=int, required=True)
    a = p.parse_args()
    severe = not a.normal
    try:
        nums = [v for k in ("km", "from_km", "to_km", "last_oil_km") if (v := getattr(a, k, None)) is not None]
        if any(not 0 <= n <= 1_000_000 for n in nums):
            raise ValueError("العداد يجب أن يكون بين 0 و1,000,000 كم")
        if a.cmd != "cost" and not 2020 <= a.year <= 2027:
            raise ValueError("المرجع يغطي K5 جيل DL3 فقط (2020–2027)")
        if a.cmd != "due" and a.to_km <= a.from_km:
            raise ValueError("to-km يجب أن يكون أكبر من from-km")
        print(f"الجدول: {'الاستخدام الشاق' if severe else 'الاستخدام العادي'} — الشرق الأوسط\n")
        {"due": cmd_due, "plan": cmd_plan, "cost": cmd_cost}[a.cmd](a, severe)
        if a.cmd != "due":
            print("\nأسعار كيا السعودية، يونيو 2025؛ الضريبة غير مذكورة. الزيارات البينية بسعر زيت وفلتر، ومحتوى باقة الوكالة قد يختلف عن الأعمال أعلاه."
                  " لا تشمل القير والكفرات والفحمات والبطارية"
                  + (". ما بعد 100,000 كم امتداد تقديري لنمط القائمة" if a.to_km > 100000 else "") + ".")
    except ValueError as e:
        sys.exit(f"خطأ: {e}")


if __name__ == "__main__":
    main()
