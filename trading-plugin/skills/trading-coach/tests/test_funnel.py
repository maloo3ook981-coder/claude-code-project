"""فحص سريع بلا شبكة: python3 tests/test_funnel.py"""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import tasi_funnel as t  # noqa: E402

for x, y in {"1.02B": 1.02e9, "-824.81M": -824.81e6, "28.24%": 28.24, "-917,402": -917402}.items():
    assert math.isclose(t.num(x), y), x
assert all(t.num(x) is None for x in ("n/a", "-", "Upgrade", "", None))

book = {"1": {"العصيمي": "نعم", "الراجحي": "نعم"}, "2": {"الراجحي": "نعم", "البلاد": "نعم"},
        "3": {"العصيمي": "نعم", "الإنماء": "نعم"}, "4": {"البلاد": "لا"}}
assert [t.shariah(k, book)[0] for k in "12345"] == [True, False, True, False, None]
assert t.shariah("1", {})[0] is None  # غياب الملف لا يعني النجاح

Q = {"mom": 1, "vol": .01, "s100": 5}


def stock(s, sig, market=True):
    return {"s": s, "n": s, "g": "x", "d": "d", "c": 10, "p": 0, "val": 9e6, "q": Q, "sig": sig,
            "cond": {k: [("أ", True, ""), ("ب", k in sig, "")] for k in t.SHORT},
            "gate": [(market, ""), (True, ""), (True, ""), (True, "")]}


rows = lambda m: [stock("1", {"turtle": 9}, m), stock("2", {"turtle": 9}, m), stock("3", {}, m)]
f, fin, wait, loose = t.trade_track(rows(True), {"d": "d"}, book)
assert [r["s"] for r in fin] == ["1"] and len(wait) == 3 and [r["s"] for r in loose] == ["2"]
assert [x[2] for x in f.stages][-3:] == [3, 2, 1]
f, fin, wait, _ = t.trade_track(rows(False), {"d": "d"}, book)
# القواعد الأربعة والاستراتيجيات الست تظهر لقائمة الانتظار حتى لو توقف القمع عند حالة السوق
assert all(len(r["rules"]) == 4 and len(r["st"]) == 6 for r in wait) and wait[0]["rules"][3][1] is False
assert list(t.SHORT) == list(t.tt.STRATS)
cells = {n: t.mark(n, s, c) for n, _, s, c in wait[0]["st"]}
assert cells["السلاحف"] == "✅ 2 من 2" and cells["ارتداد"] == "🟡 1 من 2" and cells[t.SHORT["trend200"]] == "نعم"
assert t.mark("السلاحف", False, [("أ", False, "")]) == "0 من 1"  # شرط وحيد لم يتحقق ليس «قريباً»
assert not fin and len(wait) == 3  # السوق غير المناسب يمنع الدخول ولا يفرغ قائمة الانتظار
f, fin, *_ = t.trade_track(rows(True), {"d": "d"}, {})
assert not fin and len(f.missing) == 2  # بلا قوائم شرعية لا يجتاز أحد
old = {"d": "1", "market_ok": False, "trade": {}, "wait": {"9": "ط"}, "invest": {"1": "أ"}}
new = {"d": "2", "market_ok": True, "trade": {"9": "ط"}, "wait": {}, "invest": {"1": "أ"}}
assert t.changes(old, old) == [] and len(t.changes(old, new)) == 3

# قراءة القوائم: أول شركة في القطاع مدموجة مع عنوانه، والصفحة المتغيرة تُرفض
head = ["رمز السهم", "شركة", "الراجحي المالية 2026-03-31", "د.محمد بن سعود العصيمي 2026-10-26", "البلاد المالية 2026-03-31", ""]
body = [["الطاقة 1000", "أ", "✔", "✔", "", ""]] + [[str(1001 + i), "ب", "✔", "✔" if i % 2 else "", "✔", ""] for i in range(250)]
t.page = lambda url: ([head] + body, "")
b = t.shariah_lists()
assert len(b) == 251 and t.shariah("1000", b)[0] and t.shariah("1001", b)[0] is False and t.shariah("1002", b)[0]
t.page = lambda url: ([head] + body[:20], "")
try:
    t.shariah_lists()
except ValueError:
    print("نجح الفحص")
else:
    sys.exit("قُبلت صفحة ناقصة")
