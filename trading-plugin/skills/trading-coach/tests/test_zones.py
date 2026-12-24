"""فحص مناطق الشراء والبيع بلا شبكة: python3 tests/test_zones.py"""
import os
import sys

S = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")
sys.path.insert(0, S)
import check_stock as cs  # noqa: E402
import tasi_daily as d  # noqa: E402
import zone_accum  # noqa: E402
import zones as z  # noqa: E402

SAUDI = True

# المضاربة: الحدود من R، والحالة من الإشارة لا من السعر
t = z.trade(100, 100, 90, 95, True)
assert (t["best"], t["max"], t["t2"], t["t3"]) == (105, 110, 120, 130) and "✅" in z.state(t) and "بداية" in z.where(t)
assert z.trade(100, 90, 90, 95, True) is None and z.trade(100, 100, None, 95, True) is None
assert "لا تلاحقه" in z.where({**t, "c": 111}) and "المقبولة" in z.where({**t, "c": 107})
w = z.trade(100, 106, 100, 95, False, "ينقصها: حالة السوق")
assert "⏳" in z.state(w) and "بعد إغلاق فوق" in z.row("س", "مضاربة", w)[3] and "6.0%" in z.where(w) and "فقط بعد إغلاق" in z.text(w, SAUDI)
f = z.trade(100, 111, 100, 105, False, "ينقصها: الاتجاه")                           # بعيدة: سطر بلا منطقة ولا رسم
assert z.far(f) and not z.far(w) and not z.far(t) and "لا منطقة قريبة" in z.text(f, SAUDI) and "تحته الآن" in z.text(f, SAUDI) and z.marks(f) == [] == z.marks(None)
a = z.trade(100, 101, 95, None, False, "تجميع", 106)                                 # التجميع بحده الخاص
assert a["best"] == a["max"] == 106 and "مقبول" not in z.text(a, SAUDI)

# الاستثمار
i = z.invest(60, 48.6, 54, 78, 54)
assert "10.0%" in z.where(i) and "⏳" in z.state(i) and z.invest(60, None, None, 78) is None and not z.far(i)
assert "مراجعة البيع" in z.where({**i, "c": 80}) and "بين" in z.where({**i, "c": 50}) and "أفضل" in z.where({**i, "c": 40})
assert all(len(r) == len(z.HEAD) for r in (z.row("س", "م", t), z.row("س", "م", w), z.row("س", "م", i)))
assert len(z.notes(True)) == len(z.notes(False)) == 3 and z.notes(True)[0] != z.notes(False)[0]

# إشارة السهم والشرعية
q = {"s100": 95}
r = {"s": "1", "n": "س", "g": "الطاقة", "c": 100, "atr": 2, "val": 9e6, "s50": 98, "s200": 90, "x": {"hh20": 104, "hh55": 110}, "q": q, "sig": {"turtle": 92}}
ok, no = [(True, "")] * 4, [(True, "")] * 3 + [(False, "")]
assert cs.zone({**r, "gate": ok}, True)["live"] and cs.zone({**r, "gate": ok}, True)["ref"] == 100
m = cs.zone({**r, "gate": no}, True)                                             # إشارة ينقصها شرط لا تفتح دخولاً
assert not m["live"] and (m["ref"], m["stop"]) == (104, 100) and "ينقصها" in m["note"]
assert cs.zone({**r, "gate": ok}, False) is None and not cs.zone({**r, "gate": ok, "val": 1e6}, True)["live"]

# التجميع من ملف المسح
S1 = {"name": "أ", "legal": True, "stage": "near", "c": 98, "plan": {"entry": 100, "stop": 94, "max": 105}}
T = zone_accum.rows({"stocks": {"1": S1, "2": {**S1, "legal": None}, "3": {**S1, "stage": "recent"}, "4": {**S1, "stage": "break", "c": 100}, "5": {**S1, "stage": "weak"}}})
assert [x[0] for x in T] == ["أ 4", "أ 1"] and "✅" in T[0][-1] and "⏳" in T[1][-1] and T[1][4] == "105.00"

# جدول الملخص: المستبعد وضعيف النمو والبعيد بلا صف
import datetime as dt  # noqa: E402
sah = {"cur": 5.7, "avg": 5, "ok": True, "month": "2026-12"}
R = lambda s, **k: {"s": s, "n": "ش", "c": 100, "fy": 6, "sh": (True, ""), **k}
F = {**d.NO_FC, "eps": 9, "g": .1, "rev": .1, "src": "م"}
N = [R("1"), R("2", sh=(False, "")), R("3"), R("4"), R("5", c=200, fy=3)]
got = d.zone_table([], [], {}, None, [], N, sah, {"4": {"class": "استبعاد", "date": "2026-12-20", "blocker": "", "eps27": "9"}}, {"1": F, "2": F, "3": {**F, "g": .01}, "4": F, "5": F}, dt.date(2026, 12, 24))
assert [x[0] for x in got] == ["ش 1"], got
print("✓ مناطق الشراء والبيع")
