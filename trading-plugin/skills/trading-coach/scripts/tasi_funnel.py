#!/usr/bin/env python3
"""تصفية تاسي التلقائية: تبدأ بالسوق كله، وتُسقط الشركات شرطاً بعد شرط، ولا يبقى إلا من اجتاز.

python3 tasi_funnel.py                          # المساران معاً
python3 tasi_funnel.py --json funnel.json       # مع حفظ النتائج للصفحة
python3 tasi_funnel.py --only trade             # المضاربة وحدها، نحو نصف دقيقة

مسار المضاربة: السيولة، ثم الشروط الأربعة، ثم إشارة من الاستراتيجيات، ثم الشرعية.
مسار الاستثمار: ما يمكن فحصه آلياً من فلتر تاسي 4.2، ثم الشرعية. الأطراف ذات العلاقة ورأي المراجع والضريبة
وEPS 2027E تحتاج تحققاً، فأعلى نتيجة هنا «مرشح للتحقق» وليست «جاهز».

المساران منفصلان عمداً: اشتراطهما معاً خفض نتيجة الاختبار (references/evidence-and-markets.md).
المصادر: query1.finance.yahoo.com للأسعار ومكان الفوائد المدفوعة، وstockanalysis.com للقوائم، وwww.argaam.com للشرعية.
"""
import argparse
import csv
import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_stock as cs  # noqa: E402
import trade_tool as tt  # noqa: E402

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets")
FINANCIAL = {"البنوك", "التأمين", "الخدمات المالية"}  # لها معايير منفصلة في الفلتر
LISTS = ("العصيمي", "الراجحي", "الإنماء", "البلاد")
SHARIAH = "https://www.argaam.com/ar/company/shariahcompanies/3/3/3"
SOURCE = "https://stockanalysis.com/quote/tadawul/"
YAHOO = "https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/"
RULES = (1, 2, 3, 0)  # ترتيب القواعد الأربعة في القمع: القوة، الهدوء، الاتجاه، ثم حالة السوق
SHORT = {"trend200": "متابعة الاتجاه (حالة)", "turtle": "السلاحف", "breakout": "اختراق 20", "pullback": "ارتداد",
         "rsi2": "RSI(2)", "squeeze": "بولنجر"}
VERIFIED_DAYS = 120  # بعدها يكون التقدير اليدوي قد سبق نتائج ربع جديد على الأقل


class Blocked(Exception):
    """المصدر رفض الاتصال. لا يُعاد الطلب ولا يُتحايل عليه."""


# ---------- القوائم المالية ----------
def page(url):
    req = urllib.request.Request(url, headers={"User-Agent": "tasi-funnel/1.0"})
    for k in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                s = r.read().decode("utf-8", "replace")
            break
        except urllib.error.HTTPError as x:
            if x.code in (401, 403, 429):
                raise Blocked(f"{x.code}") from x
            if x.code == 404 or k == 2:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if k == 2:
                raise
        time.sleep(2 * (k + 1))
    s = re.sub(r"<script.*?</script>|<style.*?</style>", "", s, flags=re.S)
    cell = lambda x: re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", x))).strip()
    rows = [[cell(c) for c in re.findall(r"<t[dh]\b.*?</t[dh]>", tr, flags=re.S)]
            for tr in re.findall(r"<tr\b.*?</tr>", s, flags=re.S)]
    return [r for r in rows if len(r) > 1], s


def num(x):
    """رقم المصدر بوحداته: 1.02B أو -824.81M أو 28.24%. الشرطة وn/a تعني غير متاح."""
    m = re.fullmatch(r"([-−]?[\d,]*\.?\d+)\s*([KMBT%]?)", (x or "").strip())
    if not m:
        return None
    return float(m[1].replace(",", "").replace("−", "-")) * {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}.get(m[2], 1)


def stats(sym):
    d = {}
    for r in page(f"{SOURCE}{sym}/statistics/")[0]:
        if len(r) == 2:
            d.setdefault(r[0], r[1])
    g = lambda k: num(d.get(k))
    # المصدر يحذف سطر ربح السهم عند الخسارة، فالحكم على صافي الربح
    return {"shares": g("Shares Outstanding"), "fpe": g("Forward PE"), "roic": g("Return on Invested Capital (ROIC)"),
            "ebitda": g("EBITDA"), "eps": g("Earnings Per Share (EPS)"), "netcash": g("Net Cash"), "ni": g("Net Income")}


def interest(sym):
    """الفوائد المدفوعة بالمليون حسب مكانها في قائمة التدفقات: {"a" سنوي أو "t" آخر 12 شهراً: {"2025-12": (في التمويل، في التشغيل)}}.

    المعايير الدولية تسمح بالمكانين. ما سُجل في التشغيل مخصوم من النقد الحر أصلاً، وما سُجل في التمويل ليس مخصوماً.
    """
    kinds = {f"{p}InterestPaid{c}": (k, i) for p, k in (("annual", "a"), ("trailing", "t")) for i, c in enumerate(("CFF", "CFO"))}
    now = int(time.time())
    req = urllib.request.Request(f"{YAHOO}{sym}.SR?type={','.join(kinds)}&period1={now - 6 * 366 * 86400}&period2={now}",
                                 headers={"User-Agent": "Mozilla/5.0"})
    for n in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                j = json.load(r)
            break
        except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError):
            if n == 2:
                raise
            time.sleep(2 * (n + 1))
    out = {"a": {}, "t": {}, "cur": None}
    for r in j["timeseries"]["result"]:
        key = r["meta"]["type"][0]
        for x in r.get(key) or []:
            if x and key in kinds:
                (k, i), ym = kinds[key], x["asOfDate"][:7]
                v = list(out[k].get(ym, (0, 0)))
                v[i] = abs(x["reportedValue"]["raw"]) / 1e6
                out[k][ym], out["cur"] = tuple(v), x.get("currencyCode")
    return out


def financed(y, kind, ym, paid, cur):
    """ما يجب خصمه لفترة تنتهي في ym. paid إجمالي الفوائد في مصدر القوائم أو None. يعيد None إذا وُجدت فوائد ولم يُعرف مكانها."""
    v = y[kind].get(ym)
    if v and y["cur"] == cur:
        return v[0]
    # المصدر الثاني يتأخر أحياناً ربعاً: المكان من آخر فترة معلنة، والمبلغ من مصدر القوائم
    last = v or next((y[k][max(y[k])] for k in ("t", "a") if y[k]), None)
    if last is None:
        return None if paid else 0
    if not last[0]:
        return 0
    if paid is not None:
        return paid * last[0] / sum(last)
    return last[0] if y["cur"] == cur else None


def cash(sym):
    """النقد والربح لآخر 12 شهراً ولآخر 3 سنوات مالية مكتملة، بعملة القوائم. النقد بعد الإيجار وبعد كل الفوائد المدفوعة."""
    rows, raw = page(f"{SOURCE}{sym}/financials/cash-flow-statement/")
    cur = re.search(r"Currency is\s*(?:<[^>]*>)*\s*([A-Z]{3})", raw) or re.search(r"[Mm]illions\s+([A-Z]{3})\b", raw)
    cur = cur and cur[1]
    head = next((r for r in rows if r[0] == "Fiscal Year"), [])
    ends = next((r for r in rows if r[0] == "Period Ending"), [])
    pick = {}
    for r in rows:
        if r[0] in ("Net Income", "Free Cash Flow", "Free Cash Flow After Leases", "Lease Payments", "Cash Interest Paid"):
            pick.setdefault(r[0], [num(x) for x in r])
    ttm = head.index("TTM") if "TTM" in head else None
    fy = [i for i, h in enumerate(head) if re.fullmatch(r"FY \d{4}", h)][:3]
    f, n, a, l, paid = (pick.get(k) for k in ("Free Cash Flow", "Net Income", "Free Cash Flow After Leases", "Lease Payments", "Cash Interest Paid"))

    def end(i):
        m = re.search(r"([A-Z][a-z]{2} \d{1,2}, \d{4})$", ends[i]) if i is not None and i < len(ends) else None
        return str(dt.datetime.strptime(m[1], "%b %d, %Y").date()) if m else None
    try:
        y, lost = interest(sym), None
    except Exception as x:  # بلا هذا المصدر لا يُعرف مكان الفوائد، والتخمين قد يخصمها مرتين أو يهملها
        y, lost = None, f"تعذر مصدر الفوائد ({str(x)[:40]})"

    def due(i):
        return financed(y, "t" if i == ttm else "a", (end(i) or "")[:7], abs(paid[i]) if paid and paid[i] is not None else None, cur) if y else None

    def after(i):
        v = a[i] if a and a[i] is not None else None
        if v is None and f and f[i] is not None:
            v = f[i] + ((l[i] if l else 0) or 0)  # المدفوعات مسجلة بالسالب
        d = due(i)
        return None if v is None or d is None else v - d
    ok = len(fy) == 3 and n and all(n[i] is not None and after(i) is not None for i in fy)
    return {"cur": cur, "fcf": after(ttm) if ttm else None, "ni": n[ttm] if n and ttm else None,
            "fcf3": sum(after(i) for i in fy) if ok else None, "ni3": sum(n[i] for i in fy) if ok else None,
            "int": due(ttm) if ttm else None, "int3": sum(due(i) for i in fy) if ok else None, "lost": lost,
            "end": end(ttm if ttm else fy[0]) if ttm or fy else None}


def roic_history(sym):
    for r in page(f"{SOURCE}{sym}/financials/ratios/")[0]:
        if r[0].startswith("Return on Invested Capital"):
            v = [x for x in map(num, r[2:]) if x is not None]
            return sum(v) / len(v) if len(v) >= 3 else None
    return None


def many(fn, syms, workers=3):
    """يجلب بهدوء. الرفض يوقف المسار كله، وتعذر شركة واحدة يجعلها «ناقصة»."""
    def one(s):
        try:
            return fn(s)
        except Blocked:
            raise
        except Exception as x:  # تعذر صفحة شركة واحدة
            return {"err": str(x)[:80]} if fn is not roic_history else None
    with ThreadPoolExecutor(workers) as ex:
        return dict(zip(syms, ex.map(one, syms)))


# ---------- الملفات المساندة ----------
def load_sah(path):
    """عائد «صح» الحالي ومتوسط 6 أشهر. يُقبل شهر الملف أو الذي قبله فقط، لأن العائد يحرك كل العتبات."""
    with open(path, encoding="utf-8") as fh:
        j = json.load(fh)
    r = j["rates"]
    if len(r) != 6 or not all(0 < x < 20 for x in r):
        sys.exit("ملف «صح» يحتاج 6 عوائد شهرية، والأحدث في الآخر")
    y, m = map(int, j["month"].split("-"))
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=3)))
    age = (now.year - y) * 12 + now.month - m
    return {"cur": r[-1], "avg": sum(r) / 6, "month": j["month"], "ok": 0 <= age <= 1,
            "rates": r, "source": j.get("source")}


def load_csv(path):
    if not path or not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return {r["symbol"]: r for r in csv.DictReader(fh)}


def excluded(sym, known, today):
    """سبب الاستبعاد في آخر فحص كامل حديث، أو None. الرسوب المؤكد يدوياً لا تراه مراحل الأرقام."""
    k = known.get(sym)
    ok = k and k["class"].startswith("استبعاد") and 0 <= (today - dt.date.fromisoformat(k["date"])).days <= VERIFIED_DAYS
    return f"{k['blocker']} ({k['date']})" if ok else None


def shariah_lists():
    """قوائم أرقام: صف لكل سهم، وعمود لكل جهة بتاريخ تحديثها. قائمة الإنماء ليست في الصفحة."""
    rows, _ = page(SHARIAH)
    head = next(r for r in rows if r[0].startswith("رمز"))
    col = {k: i for i, h in enumerate(head) for k in LISTS if k in h}
    date = {k: m[0] for k, i in col.items() if (m := re.search(r"\d{4}-\d{2}-\d{2}", head[i]))}
    book = {}
    for r in rows:
        m = re.search(r"(?:^|\s)(\d{4})$", r[0])  # أول شركة في كل قطاع مدموجة مع عنوان القطاع
        if m and len(r) > max(col.values()):
            book[m[1]] = {"symbol": m[1], **{k: "نعم" if "✔" in r[i] else "لا" for k, i in col.items()}}
    # تغير شكل الصفحة يجب أن يوقف القراءة، لا أن يعطي قائمة فارغة تبدو صحيحة
    if not {"العصيمي", "الراجحي"} <= set(date) or len(book) < 200 or any(
            sum(r[k] == "نعم" for r in book.values()) < 50 for k in ("العصيمي", "الراجحي")):
        raise ValueError("شكل صفحة القوائم تغيّر")
    note = "، ".join(f"{k} {d}" for k, d in date.items())
    return {s: {**r, "date": note} for s, r in book.items()}


def shariah(sym, book):
    """قاعدة الفلتر: العصيمي أو الراجحي مع قائمة ثانية منهما أو الإنماء. الراجحي والبلاد معاً لا يكفيان."""
    if not book:
        return None, "لم تُفحص: ملف القوائم غير متاح"
    r = book.get(sym)
    if not r:
        return None, "ليس في الملف"
    inn = [k for k in LISTS if r.get(k) == "نعم"]
    ok = len({"العصيمي", "الراجحي", "الإنماء"} & set(inn)) >= 2
    return ok, ("، ".join(inn) if inn else "ليس في أي قائمة") + ("" if ok or not inn else " فقط، ولا يكفي")


# ---------- القمع ----------
class Funnel:
    def __init__(self, rows):
        self.left, self.stages, self.missing = rows, [("كل الشركات", "", len(rows), [])], []

    def step(self, name, rule, test):
        """test يعيد (نجح أم لا أم None، السبب). الناقص يخرج إلى قائمة مستقلة ولا يُعد راسباً."""
        keep, out = [], []
        for r in self.left:
            ok, why = test(r)
            if ok:
                keep.append(r)
            else:
                out.append((r["s"], r["n"], why))
                if ok is None:
                    self.missing.append((r["s"], r["n"], name, why))
        self.left = keep
        self.stages.append((name, rule, len(keep), out))
        return keep


def trade_track(res, m, book):
    good = [r for r in res if "err" not in r]
    f = Funnel(res)
    f.step("متداولة", "لها أسعار وكميات على آخر إغلاق",
           lambda r: (False, r["err"]) if "err" in r else (r["d"] == m["d"], f"آخر سعر {r['d']}"))
    f.step("السيولة", "5 ملايين ريال يومياً فأكثر",
           lambda r: ((r["val"] or 0) >= cs.MIN_VALUE, f"{(r['val'] or 0) / 1e6:.1f} مليون"))
    for j, (name, rule) in ((1, ("القاعدة 1: قوة السهم", "من أقوى ثلث في سنة دون آخر شهر")),
                            (2, ("القاعدة 2: هدوء السهم", "ليس من أكثر ثلث الأسهم تذبذباً")),
                            (3, ("القاعدة 3: الاتجاه", "الإغلاق فوق متوسط 100 يوم"))):
        f.step(name, rule, lambda r, j=j: r["gate"][j])
    wait = list(f.left)
    f.step("القاعدة 4: حالة السوق", "أكثر من نصف الأسهم السائلة فوق متوسط 200", lambda r: r["gate"][0])
    f.step("الاستراتيجيات الست", "اكتملت شروط واحدة من خمس استراتيجيات دخول، والسادسة حالة اتجاه",
           lambda r: (bool(r["sig"]), "لا إشارة"))
    f.step("الشرعية", "قائمتان معتمدتان", lambda r: shariah(r["s"], book))
    brief = lambda r: {"s": r["s"], "n": r["n"], "g": r["g"], "c": r["c"], "p": r["p"], "mom": r["q"]["mom"],
                       "vol": r["q"]["vol"], "s100": r["q"]["s100"], "val": r["val"], "sh": shariah(r["s"], book),
                       "sig": {tt.STRATS[k][0]: v for k, v in r["sig"].items()}}
    # القواعد والاستراتيجيات شرطاً شرطاً، حتى تظهر ولو توقف القمع قبل مرحلتها
    detail = lambda r: {**brief(r), "rules": [[cs.GATES[j], *r["gate"][j]] for j in RULES],
                        "st": [[SHORT[k], tt.STRATS[k][0], k in r["sig"], c] for k, c in r["cond"].items()]}
    order = lambda x: sorted(map(detail, x), key=lambda r: -r["mom"])
    loose = [{**brief(r), "miss": [cs.GATES[j].split(":")[0] for j, (o, _) in enumerate(r["gate"]) if not o]
              + ([] if (r["val"] or 0) >= cs.MIN_VALUE else ["السيولة"])}
             for r in good if r["sig"] and "gate" in r and r["s"] not in {x["s"] for x in f.left}]
    return f, order(f.left), order(wait), loose


def invest_track(res, sah, book, known, today):
    f = Funnel(res)
    f.step("غير مالية", "البنوك والتأمين والخدمات المالية لها معايير أخرى", lambda r: (r["g"] not in FINANCIAL, r["g"]))
    f.step("السيولة", "5 ملايين ريال يومياً فأكثر", lambda r: (False, r["err"]) if "err" in r else
           ((r["val"] or 0) >= cs.MIN_VALUE, f"{(r['val'] or 0) / 1e6:.1f} مليون"))
    S = many(stats, [r["s"] for r in f.left])
    if f.left and sum("err" in x or x.get("roic") is None for x in S.values()) > 0.3 * len(S):
        raise Blocked("أكثر من 30% من صفحات القوائم وصلت ناقصة")

    def need(*ks):
        return lambda r: any(S[r["s"]].get(k) is None for k in ks)

    def test(bad, fn):
        return lambda r: (None, "الرقم غير متاح في المصدر") if bad(r) else fn(S[r["s"]])
    f.step("ربح موجب", "EBITDA وربح آخر 12 شهراً أكبر من صفر", test(need("ebitda", "ni"), lambda x: (
        x["ebitda"] > 0 and x["ni"] > 0, f"صافي الربح {x['ni'] / 1e6:,.0f} مليون، وEBITDA {x['ebitda'] / 1e6:,.0f}")))
    f.step("الجودة", "ROIC أعلى من 12%", test(need("roic"), lambda x: (x["roic"] > 12, f"ROIC {x['roic']:.1f}%")))
    f.step("الدين", "صافي الدين مع الإيجار أقل من 3 أضعاف EBITDA", test(need("netcash", "ebitda"), lambda x: (
        -x["netcash"] / x["ebitda"] < 3, f"{-x['netcash'] / x['ebitda']:.1f}x")))
    for s, x in many(cash, [r["s"] for r in f.left]).items():
        S[s]["cf"] = x
    cf = lambda r: S[r["s"]]["cf"]

    def cash3(r):
        x = cf(r)
        if x.get("fcf3") is None:
            return None, x.get("lost") or "قوائم 3 سنوات غير مكتملة في المصدر"
        if x["ni3"] <= 0:
            return False, "ربح 3 سنوات غير موجب"
        return x["fcf3"] / x["ni3"] > .7, f"{x['fcf3'] / x['ni3']:.0%}"
    f.step("النقد", "70% فأكثر من ربح 3 سنوات تحوّل إلى نقد حر بعد الفوائد", cash3)
    f.step("نقد السنة", "النقد الحر بعد الفوائد لآخر 12 شهراً أكبر من صفر", lambda r: (None, cf(r)["lost"] or "غير متاح") if cf(r)["fcf"] is None
           else (cf(r)["fcf"] > 0, f"{cf(r)['fcf']:,.0f} مليون"))
    quality = list(f.left)

    def price(r):
        """عائد الربح والنقد على إغلاق اليوم. EPS 2027E من السجل اليدوي إن كان حديثاً، وإلا فالمكرر المتوقع."""
        x, k = S[r["s"]], known.get(r["s"])
        o = {"fy": None, "ey": None, "src": None}
        if x["shares"] and cf(r).get("cur") == "SAR":
            o["fy"] = cf(r)["fcf"] * 1e6 / (x["shares"] * r["c"]) * 100
        if k and (today - dt.date.fromisoformat(k["date"])).days <= VERIFIED_DAYS:
            o["ey"], o["src"] = float(k["eps27"]) / r["c"] * 100, f"EPS 2027E بتاريخ {k['date']}"
        elif x["fpe"]:
            o["ey"], o["src"] = 100 / x["fpe"], "مكرر متوقع من المصدر، وليس EPS 2027E"
        o["ty"] = (x["eps"] or 0) / r["c"] * 100
        return o
    P = {r["s"]: price(r) for r in quality}
    hi, lo = max(sah["cur"], sah["avg"]), min(sah["cur"], sah["avg"])

    def by_cash(r):
        v = P[r["s"]]["fy"]
        if not sah["ok"]:
            return None, f"عائد «صح» قديم ({sah['month']})"
        return (None, "القيمة السوقية أو العملة غير مؤكدة") if v is None else (v > hi, f"{v:.1f}%")

    def by_eps(r):
        p = P[r["s"]]
        if p["ey"] is None:
            return None, "لا يوجد تقدير منشور"
        return p["ey"] >= hi + 4 and p["ey"] > p["ty"], f"{p['ey']:.1f}%" + (
            "" if p["ey"] > p["ty"] else "، والربح المتوقع ليس أعلى من الحالي")
    f.step("سعر النقد", f"عائد النقد الحر بعد الفوائد أعلى من «صح» ({hi:.2f}%)", by_cash)
    f.step("سعر الربح", f"عائد الربح المتوقع {hi + 4:.2f}% فأكثر", by_eps)
    f.step("الشرعية", "قائمتان معتمدتان", lambda r: shariah(r["s"], book))
    f.step("الفحص الكامل", "ليس مستبعداً في آخر فحص يدوي", lambda r: (lambda x: (x is None, x))(excluded(r["s"], known, today)))
    H = many(roic_history, [r["s"] for r in quality])

    def brief(r):
        x, p, s = S[r["s"]], P[r["s"]], r["s"]
        c = x["cf"]
        warn = []
        if H[s] is None or H[s] <= 12:
            warn.append("متوسط ROIC لعدة سنوات " + ("غير متاح" if H[s] is None else f"{H[s]:.1f}%"))
        if c["ni"] and c["ni"] > 0 and c["fcf"] / c["ni"] < .7:
            warn.append(f"نقد آخر 12 شهراً {c['fcf'] / c['ni']:.0%} من الربح")
        if -x["netcash"] / x["ebitda"] >= 2:
            warn.append(f"الدين مع الإيجار {-x['netcash'] / x['ebitda']:.1f}x، افصل القروض")
        if len(r["px"]) > 63 and r["c"] / r["px"][-64] - 1 < -.25:
            warn.append(f"هبط السعر {1 - r['c'] / r['px'][-64]:.0%} في 3 أشهر")
        if c["end"] and (today - dt.date.fromisoformat(c["end"])).days > 170:
            warn.append(f"آخر قوائم في المصدر {c['end']}")
        k = known.get(s)
        why = [f"عائد {n} {v:.1f}%" for n, v, h in (("النقد", p["fy"], hi), ("الربح المتوقع", p["ey"], hi + 4))
               if v is not None and v <= h] + (["لا تقدير منشور"] if p["ey"] is None else []) + (
            ["الربح المتوقع ليس أعلى من الحالي"] if p["ey"] is not None and p["ey"] <= p["ty"] else []) + (
            [f"مستبعد: {z}"] if (z := excluded(s, known, today)) else [])
        return {"s": s, "n": r["n"], "g": r["g"], "c": r["c"], "p": r["p"], "roic": x["roic"], "roic5": H[s],
                "debt": -x["netcash"] / x["ebitda"], "fcf3": c["fcf3"] / c["ni3"], "fy": p["fy"], "ey": p["ey"],
                "int": c["int"], "src": p["src"], "end": c["end"], "warn": warn, "why": why, "sh": shariah(s, book),
                "known": k and {"class": k["class"], "blocker": k["blocker"], "date": k["date"]}}
    left = {r["s"] for r in f.left}
    rows = [brief(r) for r in quality]
    return (f, sorted((r for r in rows if r["s"] in left), key=lambda r: -r["ey"]),
            sorted((r for r in rows if r["s"] not in left), key=lambda r: -(r["ey"] or 0)))


# ---------- المقارنة بالتشغيل السابق ----------
def summary(out):
    """ملخص صغير يُحفظ مع الصفحة: القوائم وحالة السوق، و«صح» حتى لا يضيع تحديثه بين التشغيلات."""
    pick = lambda track, key: {r["s"]: r["n"] for r in out[track][key]}
    return {"d": out["d"], "market_ok": out["up"] > cs.BREADTH, "trade": pick("trade", "final"),
            "wait": pick("trade", "wait"), "invest": pick("invest", "final"),
            "sah": {k: out["sah"][k] for k in ("month", "rates", "source")}}


def changes(old, new):
    """أسطر عمّا تغير منذ التشغيل السابق. القائمة الفارغة تعني لا تغيير."""
    lines = []
    if old["market_ok"] != new["market_ok"]:
        lines.append("حالة السوق صارت " + ("مناسبة للدخول" if new["market_ok"] else "غير مناسبة للدخول"))
    for key, name in (("trade", "قائمة مجتازي المضاربة"), ("invest", "قائمة مرشحي الاستثمار"), ("wait", "قائمة الانتظار")):
        for verb, a, b in (("دخل", new[key], old[key]), ("خرج من", old[key], new[key])):
            who = [f"{n} {s}" for s, n in a.items() if s not in b]
            if who:
                lines.append(f"{verb} {name}: {'، '.join(who)}")
    return lines


# ---------- العرض ----------
def mark(name, sig, conds):
    """خلية الجدول: عدد الشروط المتحققة. 🟡 بقي شرط واحد بعد تحقق غيره. متابعة الاتجاه حالة فلا تأخذ علامة إشارة."""
    ok = sum(c[1] is True for c in conds)
    if name == SHORT["trend200"]:
        return "نعم" if ok else "لا"
    return ("✅ " if sig else "🟡 " if 0 < ok == len(conds) - 1 else "") + f"{ok} من {len(conds)}"


def strategies(rows):
    print("\n### الاستراتيجيات الست على من اجتاز القواعد 1 إلى 3")
    if not rows:
        print("لا يوجد سهم اجتاز القواعد الثلاث الأولى.")
        return
    print("| السهم | الشرعية | " + " | ".join(SHORT.values()) + " |\n" + "|---" * (len(SHORT) + 2) + "|")
    for r in sorted(rows, key=lambda r: not r["sh"][0]):
        print(f"| {r['n']} {r['s']} | {'مكتملة' if r['sh'][0] else 'غير مكتملة'} | "
              + " | ".join(mark(n, sig, c) for n, _, sig, c in r["st"]) + " |")
    print("الرقم: الشروط المتحققة من شروط الاستراتيجية. ✅ إشارة، 🟡 بقي شرط واحد وليست إشارة.")


def show(title, f):
    print(f"\n## {title}\n| المرحلة | القاعدة | بقي | خرج |\n|---|---|---|---|")
    for name, rule, n, out in f.stages:
        print(f"| {name} | {rule} | {n} | {len(out) or ''} |")


def collect(backup, save=False):
    """أسعار السوق كله مع الشروط الأربعة، والقوائم الشرعية: (النتائج، حالة السوق أو None، القوائم، هل هي مباشرة)."""
    cos, live = cs.companies(), True
    try:
        book = shariah_lists()
    except Exception as x:  # الحجب أو تغير الصفحة: النسخة الاحتياطية بتاريخها
        book, live = load_csv(backup), False
        print(f"تعذرت القوائم الشرعية المباشرة ({x})، فاستُخدمت النسخة المحفوظة.", file=sys.stderr)
    if save and live:
        with open(backup, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, list(next(iter(book.values()))))
            w.writeheader()
            w.writerows(sorted(book.values(), key=lambda r: r["symbol"]))
    with ProcessPoolExecutor(8) as ex:
        res = list(ex.map(cs.check, *zip(*cos), chunksize=4))
    m = cs.market([r.get("q") for r in res], len(cos))
    return [cs.apply_gates(r, m) for r in res], m, book, live


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--only", choices=("trade", "invest"), help="مسار واحد فقط")
    p.add_argument("--json", help="حفظ النتائج")
    p.add_argument("--summary", help="حفظ الملخص الصغير للمقارنة القادمة")
    p.add_argument("--prev", help="ملخص التشغيل السابق، لعرض من دخل ومن خرج")
    p.add_argument("--sah", default=os.path.join(ASSETS, "sah.json"))
    p.add_argument("--shariah", default=os.path.join(ASSETS, "shariah.csv"), help="نسخة احتياطية إن تعذرت صفحة أرقام")
    p.add_argument("--save-shariah", action="store_true", help="تحديث النسخة الاحتياطية من الصفحة")
    p.add_argument("--verified", default=os.path.join(ASSETS, "verified.csv"))
    a = p.parse_args()
    sah, prev = load_sah(a.sah), None
    if a.prev and os.path.exists(a.prev):
        with open(a.prev, encoding="utf-8") as fh:
            prev = json.load(fh)
    res, m, book, live = collect(a.shariah, a.save_shariah)
    if not m:
        sys.exit("وصلت أسعار أقل من 80% من الشركات، فلم تُجرَ التصفية. أعد المحاولة لاحقاً.")
    today = dt.date.fromisoformat(m["d"])
    out = {"d": m["d"], "up": m["up"], "up1": m["up1"], "n": m["n"], "sah": sah,
           "shariah": bool(book), "shariah_live": live, "shariah_date": next((r.get("date") for r in book.values()), None)}
    pack = lambda f: {"stages": f.stages, "missing": f.missing}
    print(f"# تصفية تاسي على إغلاق {m['d']}\nحالة السوق: {m['up']:.0%} من {m['n']} سهماً سائلاً فوق متوسط 200 "
          f"(الجلسة السابقة {m['up1']:.0%})، والمطلوب أكثر من {cs.BREADTH:.0%}.")
    if book:
        print(f"القوائم الشرعية ({'مباشرة' if live else 'نسخة محفوظة'}): {out['shariah_date']}.")
    else:
        print("تنبيه: ملف القوائم الشرعية غير متاح، فلا يُعد أي سهم مجتازاً نهائياً.")
    if a.only != "invest":
        f, fin, wait, loose = trade_track(res, m, book)
        out["trade"] = {**pack(f), "final": fin, "wait": wait, "loose": loose}
        show("مسار المضاربة", f)
        line = lambda r: f"- {r['n']} {r['s']}: {r['c']:,.2f}، زخم {r['mom']:+.0%}، الشرعية: {r['sh'][1]}"
        strategies(wait)
        print(f"\nالمجتازون: {len(fin)}")
        for r in fin:
            print(line(r) + f"، {'، '.join(r['sig'])}، الوقف {max(r['sig'].values()):,.2f}، الخروج تحت {r['s100']:,.2f}")
        print(f"\nقائمة الانتظار (قوي وهادئ وفوق متوسط 100): {len(wait)}")
        print("\n".join(map(line, wait)))
        print(f"\nإشارات لم تكتمل شروطها: {len(loose)}")
        for r in loose:
            print(f"- {r['n']} {r['s']}: {'، '.join(r['sig'])}، ينقصه: {'، '.join(r['miss']) or 'الشرعية'}")
    if a.only != "trade":
        try:
            f, fin, rest = invest_track(res, sah, book, load_csv(a.verified), today)
        except Blocked as x:
            print(f"\nمسار الاستثمار توقف: مصدر القوائم رفض الاتصال أو لم يكتمل ({x}).")
            out["invest"] = {"err": str(x)}
        else:
            out["invest"] = {**pack(f), "final": fin, "near": rest}
            show("مسار الاستثمار", f)

            def line(r):
                t = f"- {r['n']} {r['s']}: {r['c']:,.2f}، ROIC {r['roic']:.0f}%، نقد 3 سنوات {r['fcf3']:.0%}"
                t += "".join(f"، {n} {r[k]:.1f}%" for n, k in (("عائد النقد", "fy"), ("عائد الربح", "ey")) if r[k] is not None)
                t += f"، الشرعية: {r['sh'][1]}"
                t += f"، آخر تصنيف كامل: {r['known']['class']} ({r['known']['date']})" if r["known"] else ""
                return t + (f"، ⚠️ {'، '.join(r['warn'])}" if r["warn"] else "")
            print(f"\nمرشحون للتحقق: {len(fin)}")
            print("\n".join(map(line, fin)))
            print(f"\nاجتازوا الجودة والنقد وتوقفوا بعدها: {len(rest)}")
            for r in rest:
                print(line(r) + (f"، المانع: {'، '.join(r['why'])}" if r["why"] else ""))
            print("\nلم يُفحص آلياً: الأطراف ذات العلاقة، رأي المراجع، الضريبة التكميلية، EPS 2027E ونموه، البنود غير المتكررة.")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
    done = len(good := [k for k in ("trade", "invest") if k in out and "err" not in out[k]]) == 2
    if done:
        new = summary(out)
        if prev:
            diff = changes(prev, new) if prev["d"] != new["d"] else ["الجلسة نفسها، فلا مقارنة"]
            print(f"\n## التغير منذ {prev['d']}\n" + ("\n".join("- " + x for x in diff) or "لا تغيير"))
        if a.summary:
            with open(a.summary, "w", encoding="utf-8") as fh:
                json.dump(new, fh, ensure_ascii=False, indent=1)
    if not a.only:
        print("\nحالة النشر:", "جاهز للنشر" if done else f"لا تنشر، اكتمل {len(good)} من مسارين")
    print("\nتحليل تعليمي وليس توصية مرخصة.")


if __name__ == "__main__":
    main()
