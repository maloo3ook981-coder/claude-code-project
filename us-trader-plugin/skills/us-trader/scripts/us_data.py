#!/usr/bin/env python3
"""جلب بيانات السوق الأمريكي: أسعار يومية، سعر اللحظة، مواعيد النتائج، وقائمة الأسهم.

المصادر: query1.finance.yahoo.com للأسعار، وstockanalysis.com لمواعيد النتائج وقائمة الأسهم وسعر احتياطي.
مكتبة بايثون القياسية فقط. الرفض لا يُتحايل عليه: يُذكر المصدر المرفوض ويبقى الرقم ناقصاً.
"""
import csv
import datetime as dt
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

NY, KSA = ZoneInfo("America/New_York"), ZoneInfo("Asia/Riyadh")
HERE = os.path.dirname(os.path.abspath(__file__))
UNIVERSE = os.path.join(HERE, "..", "assets", "us_universe.csv")
YH = "https://query1.finance.yahoo.com/v8/finance/chart/"
SA = "https://stockanalysis.com/"
UA = {"User-Agent": "Mozilla/5.0 (compatible; AI-agent)", "Accept": "application/json,text/html"}
SECTORS = {"technology": "التقنية", "healthcare": "الصحة", "financials": "المالية", "real-estate": "العقار",
           "energy": "الطاقة", "utilities": "المرافق", "industrials": "الصناعة", "materials": "المواد",
           "consumer-discretionary": "الاستهلاك الكمالي", "consumer-staples": "الاستهلاك الأساسي",
           "communication-services": "الاتصالات"}

# عطل NYSE حتى نهاية 2027. راجعها من nyse.com/trade/hours-calendars عند الشك، وحدّثها كل سنة.
HOLIDAYS = {"2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18",
            "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24"}
EARLY = {"2026-12-24", "2027-11-26"}            # إغلاق 13:00 بتوقيت نيويورك
CALENDAR_END = dt.date(2027, 12, 31)
# الفيدرالي: يوم إعلان القرار. مراجعة 12 نوفمبر 2026، واجتماع 26-27 أكتوبر 2027 بلا قرار فاستُبعد.
FOMC = ["2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09", "2027-07-28", "2027-09-15", "2027-11-17"]
CPI = ["2027-01-13", "2027-02-11", "2027-03-10", "2027-04-13", "2027-05-12", "2027-06-10", "2027-07-14",
       "2027-08-11", "2027-09-14", "2027-10-14", "2027-11-10", "2027-12-10"]


FILLED = set()                                  # أسهم أُكمل إغلاقها الأخير من شموع الساعة في هذه العملية


class SourceError(Exception):
    """تعذر المصدر أو رفض. الرسالة تذكر الموقع."""


def get(url, timeout=30):
    host = urllib.parse.urlparse(url).netloc
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise SourceError(f"{host}: HTTP {e.code}")
    except OSError as e:
        raise SourceError(f"{host}: {e}")


# ---------- التقويم ----------
def is_session(d):
    return d.weekday() < 5 and d.isoformat() not in HOLIDAYS


def sessions_between(a, b):
    """عدد الجلسات بعد a وحتى b. يوم الغد = 1."""
    n, d = 0, a
    while d < b:
        d += dt.timedelta(1)
        n += is_session(d)
    return n


def last_session(now=None):
    """تاريخ آخر جلسة مكتملة، مع 20 دقيقة لتأخر المصدر."""
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(NY)
    d = now.date()
    if not is_session(d) or now.hour * 60 + now.minute < (780 if d.isoformat() in EARLY else 960) + 20:
        d -= dt.timedelta(1)
        while not is_session(d):
            d -= dt.timedelta(1)
    return d


def clock(now=None):
    """حالة السوق الآن بتوقيت نيويورك والرياض."""
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(NY)
    d, m = now.date(), now.hour * 60 + now.minute
    end = 780 if d.isoformat() in EARLY else 960
    if not is_session(d):
        state = "مغلق (عطلة)"
    elif 570 <= m < end:
        state = "مفتوح"
    elif 240 <= m < 570:
        state = "ما قبل الافتتاح"
    elif end <= m < 1200:
        state = "ما بعد الإغلاق"
    else:
        state = "خارج الجلسة النهارية"
    n = d if is_session(d) and m < 570 else d + dt.timedelta(1)
    while not is_session(n):
        n += dt.timedelta(1)
    o = dt.datetime.combine(n, dt.time(9, 30), NY).astimezone(KSA)
    c = dt.datetime.combine(n, dt.time(13 if n.isoformat() in EARLY else 16, 0), NY).astimezone(KSA)
    return {"state": state, "ny": now, "ksa": now.astimezone(KSA), "open": o, "close": c,
            "early": n.isoformat() in EARLY, "known": d <= CALENDAR_END}


def macro(days=10, today=None):
    """قرارات الفيدرالي وبيانات التضخم خلال الأيام القادمة."""
    t = today or dt.datetime.now(NY).date()
    e = [(x, "قرار الفيدرالي، 14:00 نيويورك") for x in FOMC] + [(x, "مؤشر أسعار المستهلك CPI، 8:30 نيويورك") for x in CPI]
    return sorted((x, n) for x, n in e if 0 <= (dt.date.fromisoformat(x) - t).days <= days)


# ---------- الأسعار اليومية ----------
def ysym(s):
    return s.upper().replace(".", "-")


def hole(res, day):
    """هل أرسل المصدر جلسة day بلا إغلاق؟ يحدث ذلك أحياناً لمعظم الأسهم معاً ثم يُملأ لاحقاً."""
    off, ts = res["meta"].get("gmtoffset", 0), res.get("timestamp") or []
    return any(c is None and dt.datetime.fromtimestamp(t + off, dt.timezone.utc).date() == day
               for t, c in zip(ts[-3:], res["indicators"]["quote"][0]["close"][-3:]))


def fill(res, day, hourly):
    """يملأ جلسة day الفارغة من رد الساعات للمصدر نفسه: الإغلاق الرسمي من meta، والافتتاح والمدى من شموع الساعة.
    الحجم من شموع الساعة أقل من الرسمي لأنه بلا مزادي الافتتاح والإغلاق، فقد تفوت إشارة حجم ولا تُختلق.
    يعيد False ولا يغير شيئاً إن لم يكن الإغلاق الرسمي لذلك اليوم مؤكداً."""
    m, off = hourly["meta"], res["meta"].get("gmtoffset", 0)
    on = lambda t: dt.datetime.fromtimestamp(t + off, dt.timezone.utc).date()
    cur, nxt = on(m.get("regularMarketTime", 0)), day + dt.timedelta(1)
    while not is_session(nxt):
        nxt += dt.timedelta(1)
    c = m.get("regularMarketPrice") if cur == day else m.get("previousClose") if cur == nxt else None
    q = hourly["indicators"]["quote"][0]
    b = [x for x in zip(hourly.get("timestamp") or [], q["open"], q["high"], q["low"], q["close"], q["volume"]) if on(x[0]) == day and None not in x[1:5]]
    ev = res.get("events") or {}
    if not c or not b or abs(b[-1][4] / c - 1) > 0.03 or any(on(x["date"]) >= day for x in (ev.get("splits") or {}).values()):
        return False                            # التقسيم يجعل السعرين بمقياسين مختلفين
    i = next(i for i, t in enumerate(res["timestamp"]) if on(t) == day)
    k, adj = res["indicators"]["quote"][0], (res["indicators"].get("adjclose") or [{}])[0].get("adjclose")
    k["open"][i], k["high"][i], k["low"][i], k["close"][i] = b[0][1], max(c, *(x[2] for x in b)), min(c, *(x[3] for x in b)), c
    k["volume"][i] = sum(x[5] or 0 for x in b)
    if adj:                                     # معامل اليوم: مثل ما قبله، إلا إن كان هو نفسه يوم استحقاق التوزيعة فمثل ما بعده
        exdiv = any(on(x["date"]) == day for x in (ev.get("dividends") or {}).values())
        near = range(i + 1, len(adj)) if exdiv else range(i - 1, -1, -1)
        j = next((j for j in near if adj[j] and k["close"][j]), None)
        adj[i] = c * (adj[j] / k["close"][j] if j is not None else 1.0)
    return True


def parse_yahoo(res, now=None):
    """صفوف معدلة للتوزيعات والتقسيم. جلسة اليوم لا تدخل قبل اكتمالها، حتى لا تُحسب إشارة على سعر مؤقت."""
    if "timestamp" not in res:
        return []
    k, off = res["indicators"]["quote"][0], res["meta"].get("gmtoffset", 0)
    adj = (res["indicators"].get("adjclose") or [{}])[0].get("adjclose") or k["close"]
    rows, m = {}, res["meta"]
    on = lambda t: dt.datetime.fromtimestamp(t + off, dt.timezone.utc).date()
    n, f = len(res["timestamp"]), 1.0
    # من الأحدث إلى الأقدم: معامل التعديل ثابت بين كل توزيعين. ضجيج المصدر في الخانة السابعة يقلب إشارةً إذا تعادل الإغلاق
    # مع القمة، فيُثبَّت المعامل ما لم يتغير فعلاً
    for i in range(n - 1, -1, -1):
        t, c, a = res["timestamp"][i], k["close"][i], adj[i]
        # قبل الافتتاح يترك المصدر إغلاق أمس فارغاً، وهو موجود في meta. إهماله يؤخر التحليل يوماً دون أن يظهر ذلك
        if c is None and i == n - 1 and m.get("regularMarketPrice") and on(m.get("regularMarketTime", 0)) == on(t):
            c = a = m["regularMarketPrice"]
        if not c or not a or c <= 0 or a <= 0:
            continue
        if abs(a / c / f - 1) > 2e-5:
            f = float(f"{a / c:.6g}")
        o, h, lo, a = (float(f"{x or c:.6g}") * f for x in (k["open"][i], k["high"][i], k["low"][i], c))
        rows[on(t)] = [on(t), o, max(o, h, lo, a), min(o, h, lo, a), a, float(round((k["volume"][i] or 0) / f))]
    days = sorted(rows)
    end = res["meta"].get("currentTradingPeriod", {}).get("regular", {}).get("end")
    if days and end and (now or time.time()) < end + 1200 and \
            days[-1] == dt.datetime.fromtimestamp(end + off, dt.timezone.utc).date():
        days.pop()
    return [rows[d] for d in days]


def daily(sym, start=dt.date(2010, 1, 1), csv_dir=None):
    """صفوف [تاريخ، افتتاح، أعلى، أدنى، إغلاق، حجم]. csv_dir مجلد ملفات محلية بدل الشبكة."""
    if csv_dir:
        path = os.path.join(csv_dir, sym.upper().replace("^", "") + ".csv")
        if not os.path.exists(path):
            raise SourceError(f"لا يوجد ملف {sym} في المجلد")
        with open(path, encoding="utf-8-sig", newline="") as fh:
            rows = [[dt.date.fromisoformat(r["Date"][:10]), *(float(r[x]) for x in ("Open", "High", "Low", "Close")),
                     float(r.get("Volume") or 0)] for r in csv.DictReader(fh)]
        return sorted(r for r in rows if r[0] >= start)
    p1 = int(dt.datetime.combine(start, dt.time(), dt.timezone.utc).timestamp())
    url = f"{YH}{urllib.parse.quote(ysym(sym))}?period1={p1}&period2={int(time.time())}&interval=1d&events=div%2Csplit"
    for k in range(3):
        try:
            res = json.loads(get(url))["chart"]["result"][0]
            day = last_session()
            if hole(res, day):
                h = json.loads(get(f"{YH}{urllib.parse.quote(ysym(sym))}?range=5d&interval=1h"))["chart"]["result"][0]
                if fill(res, day, h):
                    FILLED.add(sym)
            return parse_yahoo(res)
        except SourceError as e:
            if "HTTP 429" not in str(e) and "HTTP 5" not in str(e) or k == 2:
                raise
            time.sleep(2 + 3 * k)               # ضغط على المصدر: نتمهل ولا نغيّر الهوية
        except (KeyError, TypeError, IndexError, ValueError) as e:
            raise SourceError(f"query1.finance.yahoo.com: رد غير مفهوم ({e})")


# ---------- سعر اللحظة ----------
def quote(sym):
    """آخر سعر مع وقته، ويشمل ما قبل الافتتاح وما بعد الإغلاق. المصدر الاحتياطي StockAnalysis."""
    try:
        r = json.loads(get(f"{YH}{urllib.parse.quote(ysym(sym))}?range=1d&interval=1m&includePrePost=true"))["chart"]["result"][0]
        m = r["meta"]
        out = {"src": "Yahoo", "price": m["regularMarketPrice"], "time": dt.datetime.fromtimestamp(m["regularMarketTime"], NY),
               "prev": m.get("previousClose") or m.get("chartPreviousClose"), "name": m.get("longName") or m.get("shortName") or sym,
               "ext": None, "ext_time": None}
        pts = [(t, c) for t, c in zip(r.get("timestamp") or [], (r["indicators"]["quote"][0].get("close") or [])) if c]
        reg = m.get("currentTradingPeriod", {}).get("regular", {})
        if pts and reg and not reg["start"] <= pts[-1][0] < reg["end"]:
            out["ext"], out["ext_time"] = pts[-1][1], dt.datetime.fromtimestamp(pts[-1][0], NY)
        return out
    except (SourceError, KeyError, TypeError, IndexError, ValueError) as first:
        try:
            h = get(f"{SA}stocks/{sym.lower()}/statistics/")
            p = re.search(r'quote:\{e:\w+,p:([\d.]+)', h)
            pc, u = re.search(r'[,{]cl:([\d.]+)', h), re.search(r'[,{]u:"([^"]*)"', h)
            return {"src": "StockAnalysis", "price": float(p[1]), "time": u[1], "name": sym, "prev": float(pc[1]) if pc else None, "ext": None, "ext_time": None}
        except (SourceError, TypeError, ValueError) as second:
            raise SourceError(f"تعذر السعر من المصدرين ({first}؛ {second})")


# ---------- مواعيد النتائج ----------
def earnings(sym, today=None):
    """(موعد قادم أو None، هل عُرف، وصف). الموقع يعرض آخر موعد مضى حتى يُعلن القادم، والقادم قد يكون تقديرياً."""
    today = today or dt.datetime.now(NY).date()
    try:
        m = re.search(r'id:"earningsdate",title:"[^"]*",value:"([^"]*)"', get(f"{SA}stocks/{sym.lower()}/statistics/"))
        d = dt.datetime.strptime(m[1], "%b %d, %Y").date()
    except (SourceError, TypeError, ValueError):
        return None, False, "غير معروف"
    if d >= today:
        return d.isoformat(), True, d.isoformat()
    # النتائج ربعية، فمن أعلن قبل أقل من 70 يوماً لا يعلن خلال أيام
    return None, (today - d).days < 70, f"آخر نتائج {d}، والقادم لم يُعلن"


# ---------- قائمة الأسهم ----------
def universe(path=None):
    with open(path or UNIVERSE, encoding="utf-8-sig", newline="") as fh:
        return [(r["symbol"], r["name"], r["sector"]) for r in csv.DictReader(fh)]


def refresh_universe(path=None):
    """يعيد بناء القائمة من مكونات S&P 500 وقطاعاتها. القائمة تتغير كل ربع تقريباً. path لحفظ لقطة بدل قائمة المهارة."""
    row = r'\["([A-Z.]+)","((?:[^"\\]|\\.)*)"'
    page = get(SA + "list/sp-500-stocks/")
    names = dict(re.findall(row + r",[\d.]+,", page))
    if len(names) < 450:
        raise SourceError(f"stockanalysis.com: قُرئت {len(names)} شركة فقط. تغيّر شكل الصفحة، فلم تُحدّث القائمة")
    sec = {}
    for slug, ar in SECTORS.items():
        h = get(f"{SA}stocks/sector/{slug}/")
        for s, _ in re.findall(row, h[h.find("kit.start"):]):
            sec[s] = ar
        time.sleep(0.5)
    with open(path or UNIVERSE, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["symbol", "name", "sector"])
        w.writerows((s, json.loads(f'"{n}"'), sec.get(s, "غير محدد")) for s, n in sorted(names.items()))
    return len(names), sum(s not in sec for s in names)
