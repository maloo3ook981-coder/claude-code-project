"""فحص الملخص اليومي بلا شبكة: python3 tests/test_daily.py"""
import datetime as dt
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import tasi_daily as d  # noqa: E402

near = lambda a, b, t=.006: math.isclose(a, b, abs_tol=t)

# أهداف المضاربة: الدخول 100 والوقف 95 يعني R = 5
z = d.aims(100, 95)
assert near(z["t2"], 110) and near(z["t3"], 115) and near(z["risk"], .05)
r = {"c": 9, "s50": 8, "s200": 7, "atr": .5, "x": {"hh20": 10, "hh55": 11}}
assert d.trigger(r) == ("breakout", 10, 9) and d.trigger({**r, "s50": 6}) == ("turtle", 11, 10)
assert d.trigger({**r, "s200": None})[0] == "turtle"  # سهم حديث الإدراج

# أسعار الاستثمار: الأمثلة المكتوبة في فلتر تاسي 4.2
sah = {"cur": 5.70, "avg": 29.93 / 6, "ok": True, "month": "2026-12"}
z = d.targets(3.97, 9.17, .535, sah)
assert near(z["by_eps"], 5.52) and near(z["by_cash"], 6.39) and z["bind"] == "الربح" and near(z["cap"], 5.52)
assert near(z["buy"], 4.96, .01) and near(z["sell"], 7.99) and near(z["yld"], 13.48) and near(z["req"], 9.70)
z = d.targets(47.50, 6.55, 10, sah)
assert near(z["by_eps"], 103.1, .05) and near(z["cap"], 54.6, .05) and z["bind"] == "النقد" and near(z["buy"], 49.1, .05)
z = d.targets(47.50, 128.4 / (63.95 * 47.50) * 100, 10, sah)  # بعد خصم الفوائد، ولا يتأثر الحد بتغير السعر
assert near(z["cap"], 35.22, .02) and near(z["buy"], 31.70, .02) and near(d.targets(60, 128.4 / (63.95 * 60) * 100, 10, sah)["cap"], z["cap"])
# «صح» الحالي تحت متوسطه: الحد من الأعلى منهما
z = d.targets(10, 8, 1, {"cur": 4, "avg": 5, "ok": True})
assert near(z["by_eps"], 100 / 9) and near(z["by_cash"], 16) and near(z["best"], 12.5) and near(z["sell"], 20)
# رقم ناقص أو سالب أو «صح» قديم: لا سعر دخول
assert all(x is None for x in (d.targets(10, None, 1, sah), d.targets(10, 5, None, sah), d.targets(10, 5, -1, sah),
                               d.targets(10, -2, 1, sah), d.targets(10, 5, 1, {**sah, "ok": False})))

# صفحة التوقعات: سنة ميلادية، وسنة تنتهي في مارس، وصفحة بعد صدور نتائج 2026، وصفحة بلا تقدير
rows = lambda y, end: [["Fiscal Year", f"FY {y - 1}", f"FY {y}E"], ["Period Ending", "x", end]]
t = 'According to 2 analysts polled by S&P Global, TADAWUL:2320 stock has a consensus rating of "Buy" and an average price target of SAR 1,081.50. ' \
    "Revenue This Year 3.16B from 2.86B Increased Revenue Next Year 3.35B from 3.16B EPS This Year 8.92 from 7.08 EPS Next Year 10.00 from 8.92"
x = d.read_forecast(rows(2026, "Dec 31, 2026"), t)
assert x["eps"] == 10 and near(x["g"], .121, .001) and near(x["rev"], .06, .001) and x["tgt"] == (1081.5, 2)
x = d.read_forecast(rows(2027, "Dec 31, 2027"), t)
assert x["eps"] == 8.92 and near(x["g"], .26, .001)
x = d.read_forecast(rows(2027, "Mar 31, 2027"), "EPS This Year 15.13 from 18.20 EPS Next Year 19.18 from 15.13")
assert near(x["eps"], 18.17) and x["g"] is None and x["tgt"] is None
for y, e in ((2028, "Dec 31, 2028"), (2025, "Dec 31, 2025"), (2026, "Mar 31, 2026")):
    assert d.read_forecast(rows(y, e), t)["eps"] is None  # سنة لا تعطي 2027 لا تُستخدم بدلها
assert d.read_forecast([], "")["eps"] is None and d.read_forecast(rows(2026, "Dec 31, 2026"), "EPS Next Year n/a")["eps"] is None

# السجل اليدوي الحديث مقدم، والقديم لا يُستخدم
known, fc = {"1": {"date": "2026-12-22", "eps27": "0.4505", "class": "معلّق", "blocker": "س"}}, {"eps": .54, "src": "م", "g": None, "rev": None, "tgt": None}
row = {"s": "1", "n": "أ", "c": 3.97, "fy": 9.17}
p = d.price_block(row, sah, known, fc, dt.date(2026, 12, 23))
assert near(p[0]["cap"], 4.64) and "0.54" in p[3] and p[4]
p = d.price_block(row, sah, known, fc, dt.date(2027, 6, 1))
assert near(p[0]["cap"], 5.57) and p[3] is None and p[4] is None

# المستبعد في فحص كامل حديث لا تُعرض له أسعار، والفحص القديم يُهمل
gone = {"1": {**known["1"], "class": "استبعاد"}}
assert d.tf.excluded("1", gone, dt.date(2026, 12, 24)) and not d.tf.excluded("1", gone, dt.date(2027, 6, 1)) and not d.tf.excluded("1", known, dt.date(2026, 12, 24))
near_row = {**row, "sh": (True, ""), "why": [], "int": 0}
F = d.tf.Funnel([])
T, notes, _ = d.invest_tables(F, [], [near_row], sah, gone, {"1": fc}, dt.date(2026, 12, 24), set())
assert T[-1][2] == [] and any("مستبعدة" in n and "أ 1" in n for n in notes)
assert len(d.invest_tables(F, [], [near_row], sah, known, {"1": fc}, dt.date(2026, 12, 24), set())[0][-1][2]) == 1

# التشغيل المجدول
R = lambda *a: dt.datetime(*a, tzinfo=d.RIYADH)
ix = lambda *a: {"at": R(*a)}
assert d.gate_day(ix(2026, 12, 23, 15, 20), R(2026, 12, 23, 15, 45)) is None
assert d.gate_day(ix(2026, 12, 23, 13, 0), R(2026, 12, 23, 13, 15))[0] == 3
assert d.gate_day(ix(2026, 12, 24, 15, 20), R(2026, 12, 25, 16, 0))[0] == 4  # الجمعة
assert d.gate_day(ix(2026, 12, 23, 15, 20), R(2026, 12, 24, 9, 0))[0] == 3 and d.gate_day(None, R(2026, 12, 23, 16, 0)) is None

# إغلاق فارغ في المصدر لا يحوّل تغير يومين إلى تغير يوم
bars = lambda c: {"meta": {}, "timestamp": [1_790_000_000 + 86400 * i for i in range(len(c))], "indicators": {"quote": [{"close": c}]}}
d.chart = lambda s, span: bars([10, 10, 10, 10, 10, 10, None, 11]) if span == "3mo" else None
assert d.other("x", "س")[2] == "–" and d.other("x", "س")[3] == "+10.0%"
d.chart = lambda s, span: bars([10, 10, 10, 10, 10, 10, 10, 11, None])
assert d.other("x", "س")[2] == "+10.00%"
d.chart = lambda s, span: None
assert d.other("x", "س")[1] == "غير متاح" and d.tasi() is None


# مسار المضاربة عند سوق مناسب: إشارة شرعية بأهداف، وأخرى دون شرعية بلا أهداف
def stock(s, sig, ok=True):
    q = {"mom": 1, "vol": .01, "s100": 9.5, "d": "d"}
    return {"s": s, "n": "س" + s, "g": "x", "d": "d", "c": 10, "p": 0, "val": 9e6, "q": q, "sig": sig, "atr": .2, "s50": 9, "s200": 8, "res": 11,
            "x": {"hh20": 10.5, "hh55": 11}, "cond": {k: [("أ", True, "")] for k in d.tf.SHORT}, "gate": [(ok, ""), (True, ""), (True, ""), (True, "")]}


book = {"1": {"العصيمي": "نعم", "الراجحي": "نعم"}, "2": {"الراجحي": "نعم", "البلاد": "نعم"}, "3": {"العصيمي": "نعم", "الراجحي": "نعم"}}
for good in (True, False):
    res = [stock("1", {"turtle": 9.6, "squeeze": 9.5}, good), stock("2", {"turtle": 9.6}, good), stock("3", {}, good)]
    f, fin, wait, loose = d.tf.trade_track(res, {"d": "d"}, book)
    T, notes, brief = d.trade_tables(f, fin, wait, loose, {r["s"]: r for r in res}, lambda s: "–")
    T = {t: rows for t, _, rows in T}
    sig, cond = T["مرشحو المضاربة: الدخول والوقف والأهداف"], T["قائمة الانتظار: خطة مشروطة وليست إشارة"]
    assert len(sig) == good and len(cond) == 2 - good and not any("س2" in r[0] for r in sig + cond + brief)
    assert any("س2" in n for n in notes) and len(T["القواعد الأربعة: كم بقي بعد كل مرحلة"]) == 9 and len(T["الاستراتيجيات الست على من اجتاز القواعد 1 إلى 3"]) == 3
    if good:  # الوقف الأقرب من الإشارتين، ومنه الأهداف
        assert sig[0][3].startswith("9.60") and sig[0][5].startswith("10.80") and sig[0][6].startswith("11.20")
assert '<bdi dir="ltr">2026-12-23</bdi>' in d.rtl("جلسة 2026-12-23") and '<bdi dir="ltr">2R</bdi>' in d.rtl("هدف 2R") and "<b>" not in d.rtl("<b>")
print("نجح الفحص")
