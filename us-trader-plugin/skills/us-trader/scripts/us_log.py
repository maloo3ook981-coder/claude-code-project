#!/usr/bin/env python3
"""السجل الأمامي: يسجل كل إشارة يوم ظهورها، ويتابعها صفقة ورقية حتى الخروج، ويقارنها بصندوق SPY.

  us_log.py run                      بعد كل إغلاق: لقطة القائمة الشهرية، إشارات الجلسات الجديدة، متابعة الصفقات، التقرير
  us_log.py run --sah ... --sah-month 2026-12     ومعها تصنيف us-filter لكل إشارة
  us_log.py report --html log.html   التقرير دون جلب جديد
  us_log.py close XYZ --price 41.5 --date 2027-03-02   إغلاق يدوي لسهم شُطب أو استُحوذ عليه

لماذا: الاختبار التاريخي يستخدم شركات المؤشر الناجية وحدها. ما يُسجل قبل الدخول لا يتأثر بذلك ولا بمعرفة النتيجة.
ثلاثة مسارات جنباً إلى جنب: 1.0 (الشروط الأربعة، 5% للسهم)، و1.1 (دون شرط الهدوء، الحجم عكس التذبذب حتى 7.5%، و4 أسهم للقطاع)،
وS1 (ارتداد من دعم أفقي مع الشروط الأربعة، 5% للسهم، بدل الإشارات الخمس).
الملفات نصية: signals.csv لا تُعدّل سطوره، والصفقة المغلقة لا يُعاد حسابها.
"""
import argparse
import csv
import datetime as dt
import html
import json
import math
import os
import re
import statistics as st
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import trade_tool as tt  # noqa: E402
import us_data as ud  # noqa: E402
import us_trader as ut  # noqa: E402

VERS = {"1.0": "الحالية", "1.1": "المقترحة", "S1": "ارتداد الدعم"}
NAMES = {**ut.NAMES, "support": "ارتداد من دعم أفقي"}
SLOTS, SECTOR_CAP, BASE, TILT = 20, 4, 0.05, 1.5
CATCH_UP = 15                                   # أقصى جلسات فائتة تُستدرك. ما قبلها يبقى فجوة ظاهرة في التقرير
SETTINGS = {"capital": 20000.0, "fee": 0.15, "slippage": 0.05, "min_fee": 2.0}
# معيار الحكم مكتوب قبل أول نتيجة، فلا يُغيّر بعد رؤيتها. t رُفعت من 2.0 إلى 2.4 لأن ثلاثة مسارات تزيد فرصة أن ينجح أحدها بالحظ
GOAL = {"trades": 100, "months": 12, "t": 2.4}
DAYS = ["date", "recorded_at", "ontime", "breadth", "ok", "stocks", "signals", "universe"]
SIGS = ["date", "symbol", "name", "sector", "strategies", "main", "close", "stop", "mom", "atr_pct", "median_atr", "calm", "earnings", "blocked", "ontime",
        "filter", "filter_hard", "support_stop"]
TRADES = ["version", "symbol", "name", "sector", "signal_date", "strategy", "stop_ratio", "weight", "cost_side", "status", "entry_date", "entry", "exit_date",
          "exit", "reason", "leaving", "mark_date", "mark", "net", "spy", "sessions", "ontime", "filter", "filter_hard"]
EQ = ["date", *VERS, "SPY"]


# ---------- الملفات ----------
def read(folder, name):
    path = os.path.join(folder, name)
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def write(folder, name, cols, rows):
    path = os.path.join(folder, name)
    with open(path + ".tmp", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, cols, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    os.replace(path + ".tmp", path)


def state(folder, new=None):
    path = os.path.join(folder, "state.json")
    if new is None:
        if not os.path.exists(path):
            return {}
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(new, fh, ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)


F = lambda x: float(x) if x not in ("", None) else None
D = dt.date.fromisoformat


# ---------- التسجيل ----------
def scan_days(job):
    """لقطة السهم وإشاراته عند كل جلسة مطلوبة، بما كان معروفاً عند إغلاقها فقط."""
    s, name, sector, days, csv_dir = job
    try:
        rows = ud.daily(s, days[0] - dt.timedelta(days=900), csv_dir)
        if len(rows) < 260:
            return {"s": s, "err": "تاريخ قصير"}
        b = ut.bars(rows)
        t, at = tt.indicators(b), {d: i for i, d in enumerate(b["d"])}
        out = {}
        for d in days:
            i = at.get(d)
            if i is not None and i >= 252:
                out[str(d)] = (ut.snap({k: b[k][:i + 1] for k in "dohlcv"}, {k: t[k][:i + 1] for k in ("s200", "atr")}), tt.signals(b, t, i), ut.support(b, t, i))
        return {"s": s, "n": name, "g": sector, "days": out}
    except (ud.SourceError, ValueError, ZeroDivisionError) as e:
        return {"s": s, "err": str(e)}


def deadline(d):
    """افتتاح الجلسة التالية: ما سُجل قبله دليل أمامي خالص."""
    n = d + dt.timedelta(1)
    while not ud.is_session(n):
        n += dt.timedelta(1)
    return dt.datetime.combine(n, dt.time(9, 30), ud.NY)


def snapshot(folder, day, csv_dir):
    """لقطة شهرية لمكونات المؤشر. اللقطات المتراكمة هي قائمة العضوية التاريخية التي تنقصنا اليوم."""
    os.makedirs(os.path.join(folder, "universe"), exist_ok=True)
    have = sorted(os.listdir(os.path.join(folder, "universe")))
    name = f"{day:%Y-%m}.csv"
    path = os.path.join(folder, "universe", name)
    if name in have or csv_dir:
        return path if name in have else None
    try:
        ud.refresh_universe(path)
        return path
    except ud.SourceError as e:
        last = os.path.join(folder, "universe", have[-1]) if have else None
        print(f"تنبيه: تعذرت لقطة القائمة ({e}). استُخدمت {have[-1] if have else 'قائمة المهارة'}.", file=sys.stderr)
        return last


def record(folder, days, a, now):
    """يضيف إشارات الجلسات المطلوبة. يعيد الجلسات التي سُجلت فعلاً."""
    uni_path = snapshot(folder, days[-1], a.csv_dir)
    uni = ud.universe(uni_path)
    with ProcessPoolExecutor(8) as ex:
        S = list(ex.map(scan_days, [(*x, days, a.csv_dir) for x in uni], chunksize=4))
    log, seen = read(folder, "days.csv"), []
    known = {r["date"] for r in log}            # إشارات بلا يوم مثبت بقايا تشغيل انقطع، فتُحذف ويُعاد تسجيل يومها
    sig = [r for r in read(folder, "signals.csv") if r["date"] in known]
    for d in days:
        k = str(d)
        got = [(x, *x["days"][k]) for x in S if k in x.get("days", {})]
        m = ut.market([{"q": q} for _, q, _, _ in got] + [{}] * (len(S) - len(got)))
        if not m:
            print(f"تنبيه: {k} لم تُسجل. وصلت بيانات {len(got)} من {len(S)} سهماً، والمطلوب 80%.", file=sys.stderr)
            break                               # لا نتجاوز جلسة ناقصة، وإلا ضاعت إشاراتها
        ontime = int(now < deadline(d))
        med = st.median(q["vol"] for _, q, _, _ in got if q["vol"])
        rows = []
        if m["up"] > ut.BREADTH:
            for x, q, sg, sup in got:
                g = [bool(o) for o, _ in ut.gates(q, m)]
                if (sg or sup and g[2]) and q["val"] >= ut.MIN_VALUE and g[1] and g[3]:
                    main = max(sg, key=sg.get) if sg else ""
                    rows.append({"date": k, "symbol": x["s"], "name": x["n"], "sector": x["g"], "strategies": "+".join(sg), "main": main,
                                 "close": f"{q['c']:.6g}", "stop": f"{sg[main]:.6g}" if sg else "", "support_stop": f"{sup:.6g}" if sup else "", "mom": f"{q['mom']:.4f}", "atr_pct": f"{q['vol']:.5f}",
                                 "median_atr": f"{med:.5f}", "calm": int(g[2]), "ontime": ontime,
                                 "blocked": "مالية" if x["g"] == "المالية" else ""})
        rows.sort(key=lambda r: -float(r["mom"]))
        enrich(rows, d, a, ontime)
        sig += rows
        seen.append(d)
        log.append({"date": k, "recorded_at": now.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "ontime": ontime, "breadth": f"{m['up']:.4f}",
                    "ok": int(m["up"] > ut.BREADTH), "stocks": m["n"], "signals": len(rows), "universe": os.path.basename(uni_path or "المهارة")})
    write(folder, "signals.csv", SIGS, sig)     # الإشارات قبل الأيام، حتى لا يُثبت يوم ضاعت إشاراته
    write(folder, "days.csv", DAYS, log)
    return seen


def enrich(rows, d, a, ontime):
    """موعد النتائج لكل إشارة، وتصنيف us-filter للمسجلة في وقتها فقط، لأن الفلتر يعطي بيانات اليوم لا بيانات الماضي."""
    if a.csv_dir:
        return

    def one(r):
        e, known, text = ud.earnings(r["symbol"], d)
        r["earnings"] = e or ("بعيدة" if known else "غير معروف")
        if e and ud.sessions_between(d, dt.date.fromisoformat(e)) <= ut.EARN_BLOCK:
            r["blocked"] = r["blocked"] or "نتائج قريبة"
        if a.sah and ontime and r["blocked"] != "مالية":
            f, err = ut.fundamentals(r["symbol"], a)
            r["filter"], r["filter_hard"] = (f["cls"], int(bool(f["hard"]))) if f else ("تعذر", "")
            if err:
                print(f"تنبيه: {r['symbol']}: {err}", file=sys.stderr)
    with ThreadPoolExecutor(3) as ex:           # وتيرة هادئة مع الموقع
        list(ex.map(one, rows))


# ---------- المتابعة ----------
def series(sym, start, csv_dir):
    """أسعار السهم مفهرسة بالتاريخ. None إن حذفه المصدر، وهو ما يحدث بعد الشطب."""
    try:
        rows = ud.daily(sym, start, csv_dir)
    except ud.SourceError as e:
        if "HTTP 404" in str(e) or "لا يوجد ملف" in str(e):
            return None
        raise                                   # انقطاع مؤقت: يتوقف التحديث كله ولا يتقدم التاريخ
    c = [r[4] for r in rows]
    return {"at": {r[0]: i for i, r in enumerate(rows)}, "r": rows, "s100": tt.sma(c, 100)} if rows else None


def spy_ret(spy, r, day, at_open):
    i, j = spy["at"][D(r["entry_date"])], spy["at"][day]
    return spy["r"][j][1 if at_open else 4] / spy["r"][i][1] - 1


def net(r, px):
    c = float(r["cost_side"])
    return px * (1 - c) / (float(r["entry"]) * (1 + c)) - 1


def choose(ver, cands, pos):
    """ما يُطلب شراؤه عند الافتتاح التالي: الأقوى زخماً أولاً ضمن المراكز الشاغرة وحد القطاع."""
    stay = [p for p in pos if p["leaving"] != "1"]
    free, held, out = SLOTS - len(stay), {p["symbol"] for p in pos}, []
    count = {}
    for p in stay:
        count[p["sector"]] = count.get(p["sector"], 0) + 1
    for s in cands:
        if len(out) >= free:
            break
        if s["symbol"] in held or s["blocked"] or (ver != "1.1" and s["calm"] != "1") or not s["support_stop" if ver == "S1" else "stop"]:
            continue
        if ver == "1.1":
            if count.get(s["sector"], 0) >= SECTOR_CAP:
                continue
            count[s["sector"]] = count.get(s["sector"], 0) + 1
        out.append(s)
    return out


def advance(folder, spy, days, a, cfg):
    """يمرر الجلسات الجديدة واحدة بعد أخرى على الصفقات. الترتيب نفسه في us_backtest: خروج الافتتاح، ثم الدخول، ثم الوقف، ثم متوسط 100."""
    trades, eq = read(folder, "trades.csv"), read(folder, "equity.csv")
    by = {}
    for s in read(folder, "signals.csv"):
        by.setdefault(s["date"], []).append(s)
    order = sorted(spy["at"])
    prev = {d: order[spy["at"][d] - 1] for d in days if spy["at"][d]}
    need = {r["symbol"] for r in trades if r["status"] == "مفتوحة"} | {s["symbol"] for d in days for s in by.get(str(prev.get(d)), []) if not s["blocked"]}
    first = min([D(r["entry_date"]) for r in trades if r["status"] == "مفتوحة"] + [days[0]]) - dt.timedelta(days=200)
    with ThreadPoolExecutor(6) as ex:
        P = dict(zip(sorted(need), ex.map(lambda s: series(s, first, a.csv_dir), sorted(need))))
    for d in days:                              # سهم أو اثنان بلا سعر: إيقاف أو شطب. أكثر من ذلك: المصدر لم يكتمل، والمتابعة عليه تُفوّت خروجاً بصمت
        lost = [s for s in need if P[s] and d not in P[s]["at"] and max(P[s]["at"]) >= prev[d]]
        if len(lost) > max(2, 0.1 * len(need)):
            raise ud.SourceError(f"أسعار {d} ناقصة لعدد {len(lost)} من {len(need)} سهماً تحت المتابعة")
    for r in trades:                            # توزيعة جديدة تغيّر الأسعار المعدلة، فيُعاد سعر الدخول من السلسلة نفسها
        p = P.get(r["symbol"]) if r["status"] == "مفتوحة" else None
        if p and D(r["entry_date"]) in p["at"]:
            r["entry"] = f"{p['r'][p['at'][D(r['entry_date'])]][1]:.6g}"
    cost0 = (cfg["fee"] + cfg["slippage"]) / 100

    def finish(r, d, px, why, at_open):
        r.update(status="مغلقة", exit_date=str(d), exit=f"{px:.6g}", reason=why, leaving="", mark="", mark_date="", net=f"{net(r, px):.5f}",
                 spy=f"{spy_ret(spy, r, d, at_open):.5f}")
    for d in days:
        for ver in VERS:
            pos = [r for r in trades if r["version"] == ver and r["status"] == "مفتوحة"]
            plan = choose(ver, by.get(str(prev.get(d)), []), pos)
            for r in pos:
                p = P.get(r["symbol"])
                if p and d in p["at"] and r["leaving"] == "1":
                    finish(r, d, p["r"][p["at"][d]][1], "كسر متوسط 100", True)
            used = sum(float(r["weight"]) for r in trades if r["version"] == ver and r["status"] == "مفتوحة")
            for s in plan:
                p = P.get(s["symbol"])
                j = p["at"].get(d) if p else None
                k = p["at"].get(D(s["date"])) if p else None
                if j is None or k is None:
                    continue
                ratio, o = float(s["support_stop" if ver == "S1" else "stop"]) / float(s["close"]), p["r"][j][1]
                if o <= p["r"][k][4] * ratio:
                    continue
                w = BASE if ver != "1.1" else BASE * min(TILT, float(s["median_atr"]) / float(s["atr_pct"]))
                got = min(w, 1 - used)
                if got < w / 2:
                    break
                used += got
                cost = max(cost0, cfg["min_fee"] / (got * cfg["capital"]) + cfg["slippage"] / 100)
                trades.append({"version": ver, "symbol": s["symbol"], "name": s["name"], "sector": s["sector"], "signal_date": s["date"], "strategy": "support" if ver == "S1" else s["main"],
                               "stop_ratio": f"{ratio:.6f}", "weight": f"{got:.5f}", "cost_side": f"{cost:.5f}", "status": "مفتوحة", "entry_date": str(d),
                               "entry": f"{o:.6g}", "sessions": "0", "leaving": "", "ontime": s["ontime"], "filter": s["filter"], "filter_hard": s["filter_hard"]})
            for r in trades:
                if r["version"] != ver or r["status"] != "مفتوحة":
                    continue
                p = P.get(r["symbol"])
                if not p or d not in p["at"]:
                    continue
                j, k = p["at"][d], p["at"].get(D(r["signal_date"]))
                _, o, _, lo, c, _ = p["r"][j]
                stop = p["r"][k][4] * float(r["stop_ratio"]) if k is not None else 0
                r["sessions"] = str(int(r["sessions"]) + 1)
                if lo <= stop:
                    finish(r, d, min(o, stop), "الوقف", False)
                    continue
                r.update(mark=f"{c:.6g}", mark_date=str(d), net=f"{net(r, c):.5f}", spy=f"{spy_ret(spy, r, d, False):.5f}",
                         leaving="1" if p["s100"][j] is not None and c < p["s100"][j] else "")
        base = D(eq[0]["date"]) if eq else prev[d]
        if not eq:
            eq.append({"date": str(base), **{v: "0" for v in VERS}, "SPY": "0"})
        tot = {v: sum(float(r["weight"]) * float(r["net"]) for r in trades if r["version"] == v and r.get("net")) for v in VERS}
        eq.append({"date": str(d), **{v: f"{x:.5f}" for v, x in tot.items()}, "SPY": f"{spy['r'][spy['at'][d]][4] / spy['r'][spy['at'][base]][4] - 1:.5f}"})
    write(folder, "trades.csv", TRADES, trades)
    write(folder, "equity.csv", EQ, eq)


# ---------- التقرير ----------
def group(rows):
    """متوسط الصفقة بعد التكاليف وفرقها عن SPY في المدة نفسها، وt للفرق مجمعةً بشهر الدخول، لأن صفقات الشهر الواحد تتحرك معاً."""
    n = [float(r["net"]) for r in rows]
    x = [float(r["net"]) - float(r["spy"]) for r in rows]
    ex, by = st.mean(x) if x else 0, {}
    for r, v in zip(rows, x):
        by[r["entry_date"][:7]] = by.get(r["entry_date"][:7], 0) + v - ex
    k = len(by)
    se = math.sqrt(sum(v * v for v in by.values()) * k / (k - 1)) / len(x) if k > 1 else 0
    return {"n": len(n), "win": sum(v > 0 for v in n) / len(n) if n else 0, "avg": st.mean(n) if n else 0, "ex": ex, "t": ex / se if se else None}


def stage(closed, g, months):
    """النضج بعدد المغلقة، والحكم على الكل بسعر اليوم: المغلقة وحدها أغلبها خاسرة، لأن الرابحة تبقى مفتوحة أطول."""
    if closed < 30:
        return f"لا حكم: {closed} من 30 صفقة مغلقة. المرحلة تقيس الالتزام فقط"
    if closed < 60:
        return "لا حكم بعد: 30 صفقة لا تثبت شيئاً، حتى لو كانت رابحة"
    if closed < GOAL["trades"] or months < GOAL["months"]:
        return f"مؤشر أولي فقط. الحكم عند {GOAL['trades']} صفقة و{GOAL['months']} شهراً"
    if g["ex"] > 0 and (g["t"] or 0) >= GOAL["t"]:
        return "مؤشر أقوى: تفوقت على SPY بعد التكاليف بفرق يصعب أن يكون حظاً. ليس ضماناً"
    return "لم تتفوق على SPY بفرق مثبت. لا تنتقل إلى مال حقيقي"


def passed(folder, ver):
    """(هل اجتازت النسخة المعيار المكتوب، عدد المغلقة). يستخدمه us_trader قبل أن يقول «مرشح لصفقة»."""
    days = read(folder, "days.csv")
    pure = [r for r in read(folder, "trades.csv") if r["version"] == ver and r.get("net") and r["ontime"] == "1"]
    closed = sum(r["status"] == "مغلقة" for r in pure)
    if not days or closed < GOAL["trades"] or (D(days[-1]["date"]) - D(days[0]["date"])).days / 30.4 < GOAL["months"]:
        return False, closed
    g = group(pure)
    return g["ex"] > 0 and (g["t"] or 0) >= GOAL["t"], closed


def maxdd(xs):
    top, dd = 1.0, 0.0
    for x in xs:
        top = max(top, 1 + x)
        dd = min(dd, (1 + x) / top - 1)
    return dd


def missing(folder, spy=None):
    """جلسات بين أول تسجيل وآخره لم تُسجل. إخفاؤها يجعل السجل انتقائياً."""
    d = [D(r["date"]) for r in read(folder, "days.csv")]
    if len(d) < 2:
        return []
    have, out, x = set(d), [], d[0]
    while x < d[-1]:
        x += dt.timedelta(1)
        if ud.is_session(x) and x not in have:
            out.append(str(x))
    return out


def report(folder, path=None):
    days, sig, tr, eq, cfg = read(folder, "days.csv"), read(folder, "signals.csv"), read(folder, "trades.csv"), read(folder, "equity.csv"), state(folder)
    if not days:
        sys.exit("السجل فارغ. ابدأ بالأمر run.")
    late, gone, L = sum(r["ontime"] == "0" for r in days), missing(folder), []
    months = (D(days[-1]["date"]) - D(days[0]["date"])).days / 30.4
    pct = lambda x, n=1: f"{x:+.{n}%}".replace("-", "−")
    L.append(f"# السجل الأمامي: {days[0]['date']} إلى {days[-1]['date']}")
    L.append(f"\nالجلسات المسجلة: {len(days)}، والإشارات: {len(sig)}. " + (f"سُجل منها متأخراً بعد موعد الدخول: {late}، ولا تدخل في الحكم. " if late else "كلها سُجلت قبل موعد الدخول. ")
             + (f"جلسات لم تُسجل: {len(gone)} ({'، '.join(gone[:5])}{'…' if len(gone) > 5 else ''})." if gone else ""))
    L.append("\n| النسخة | الحكم |\n|---|---|")
    G = {}
    for v, name in VERS.items():
        mine = [r for r in tr if r["version"] == v and r.get("net")]
        pure = [r for r in mine if r["ontime"] == "1"]
        G[v] = (group([r for r in pure if r["status"] == "مغلقة"]), group(pure), mine)
        L.append(f"| {name} ({v}) | {stage(G[v][0]['n'], G[v][1], months)} |")
    L.append("\n## النتيجة بعد التكاليف\n| النسخة | مغلقة | متوسط المغلقة | مفتوحة | الرابحة من الكل | متوسط الكل | الفرق عن SPY | t | أثرها على رأس المال | أقصى هبوط |\n" + "|---" * 10 + "|")
    for v, name in VERS.items():
        c, x, mine = G[v]
        e = [float(r[v]) for r in eq]
        tv = "–" if x["t"] is None else f"{x['t']:.1f}".replace("-", "−")
        L.append(f"| {name} ({v}) | {c['n']} | {pct(c['avg'], 2) if c['n'] else '–'} | {x['n'] - c['n']} | "
                 + (f"{x['win']:.0%} | {pct(x['avg'], 2)} | {pct(x['ex'], 2)} | {tv}" if x["n"] else "– | – | – | –") + f" | {pct(e[-1]) if e else '–'} | {pct(maxdd(e), 1) if e else '–'} |")
    if eq:
        s = [float(r["SPY"]) for r in eq]
        L.append(f"| SPY احتفاظ | | | | | | | | {pct(s[-1])} | {pct(maxdd(s), 1)} |")
    L.append("\nالخاسرة تُغلق خلال أيام والرابحة تبقى أشهراً، فمتوسط المغلقة وحدها يظلم الطريقة. الحكم على الكل بآخر سعر."
             + (" عمودا رأس المال والهبوط يشملان المسجل متأخراً." if late else ""))

    def split(title, key, label):
        L.append(f"\n## {title}\n| | النسخة | صفقات | الرابحة | المتوسط | الفرق عن SPY |\n|---|---|---|---|---|---|")
        for v in VERS:
            ks = {}
            for r in G[v][2]:
                ks.setdefault(key(r), []).append(r)
            for k in sorted(ks):
                g = group(ks[k])
                L.append(f"| {label(k)} | {VERS[v]} | {g['n']}{' (عينة صغيرة)' if g['n'] < 30 else ''} | {g['win']:.0%} | {pct(g['avg'], 2)} | {pct(g['ex'], 2)} |")
    if any(G[v][2] for v in VERS):
        split("حسب الاستراتيجية (مع المفتوحة)", lambda r: r["strategy"], lambda k: NAMES.get(k, k))
        if any(r["filter"] for r in tr):
            split("حسب us-filter يوم الإشارة", lambda r: "رسوب شرعي أو رقابي" if r["filter_hard"] == "1" else r["filter"] or "لم يُفحص", lambda k: k)
        if late:
            split("حسب وقت التسجيل", lambda r: r["ontime"], lambda k: "قبل الدخول" if k == "1" else "بعد موعد الدخول")
    op = [r for r in tr if r["status"] == "مفتوحة"]
    if op:
        L.append("\n## الصفقات المفتوحة\n| السهم | النسخة | الدخول | الحجم | الربح الآن | جلسات | ملاحظة |\n|---|---|---|---|---|---|---|")
        for r in sorted(op, key=lambda r: (r["version"], -float(r["net"] or 0))):
            old = r["mark_date"] and ud.sessions_between(D(r["mark_date"]), D(cfg["last"])) > 5
            L.append(f"| {r['symbol']} {r['name']} | {VERS[r['version']]} | {r['entry_date']} | {float(r['weight']):.1%} | {pct(float(r['net'] or 0))} | {r['sessions']} | "
                     + ("⚠️ بلا سعر منذ " + r["mark_date"] + ". ابحث: شطب أم استحواذ؟ ثم استخدم close" if old else "يخرج عند الافتتاح القادم" if r["leaving"] == "1" else "") + " |")
    nxt = [s for s in sig if s["date"] == days[-1]["date"]]
    if days[-1]["date"] == cfg.get("last"):
        L.append(f"\n## إشارات {days[-1]['date']}، ودخولها عند الافتتاح التالي" + ("" if days[-1]["ok"] == "1" else "\nحالة السوق غير مناسبة، فلا إشارات."))
        for v, name in VERS.items():
            p = choose(v, nxt, [r for r in op if r["version"] == v])
            L.append(f"- **{name}:** " + ("، ".join(f"{s['symbol']} (وقف {float(s['support_stop' if v == 'S1' else 'stop']):,.2f}{'، 🚫' if s['filter_hard'] == '1' else ''})" for s in p) or "لا شيء"))
        if any(s["filter_hard"] == "1" for s in nxt):
            L.append("- 🚫 راسب في شرط شرعي أو رقابي في us-filter: يُتابع للقياس فقط، ولا يُشترى")
        out = [f"{s['symbol']} ({s['blocked']})" for s in nxt if s["blocked"]]
        if out:
            L.append("- مسجلة بلا دخول: " + "، ".join(out))
        unk = [s["symbol"] for s in nxt if s["earnings"] == "غير معروف" and not s["blocked"]]
        if unk:
            L.append("- موعد نتائجها غير معروف: " + "، ".join(unk))
    k = cfg["settings"]
    L.append(f"\nالفرضيات: رأس مال افتراضي {k['capital']:,.0f} $، عمولة {k['fee']}% بحد أدنى {k['min_fee']} $ للأمر، وانزلاق {k['slippage']}% لكل جهة، وكسور أسهم. "
             "الأسعار معدلة للتوزيعات قبل ضريبة الاستقطاع، والنقد بلا عائد. الحكم المكتوب مسبقاً: "
             f"{GOAL['trades']} صفقة مغلقة و{GOAL['months']} شهراً، وفرق موجب عن SPY لكل الصفقات بـt لا تقل عن {GOAL['t']}. الشرعية لم تُؤكد. ليس توصية مرخصة.")
    text = "\n".join(L) + "\n"
    with open(os.path.join(folder, "report.md"), "w", encoding="utf-8") as fh:
        fh.write(text)
    if path:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(page(text, eq))
    return text


NUM = re.compile(r"S&amp;P 500|\d{4}-\d\d-\d\d|[−+]?\d[\d.,]*\d%?|[−+]?\d%?|[A-Z][A-Z.]+")


def page(text, eq):
    """صفحة التقرير: المنحنى أولاً ثم الجداول. الأرقام تُعزل حتى لا تنقلب إشاراتها في النص العربي."""
    iso = lambda s: re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", NUM.sub(lambda m: f'<bdi dir="ltr">{m[0]}</bdi>', html.escape(s, quote=False)))
    out, tab, lst = [], [], []

    def flush():
        if tab:
            cells = [[c.strip() for c in r.strip("|").split("|")] for r in tab if not set(r) <= set("|-")]
            out.append('<div class="card"><table><tr>' + "".join(f"<th>{iso(c)}</th>" for c in cells[0]) + "</tr>"
                       + "".join("<tr>" + "".join(f"<td>{iso(c)}</td>" for c in r) + "</tr>" for r in cells[1:]) + "</table></div>")
            tab.clear()
        if lst:
            out.append("<ul>" + "".join(f"<li>{iso(x)}</li>" for x in lst) + "</ul>")
            lst.clear()
    for ln in text.split("\n"):
        if ln.startswith("|"):
            tab.append(ln)
        elif ln.startswith("- "):
            lst.append(ln[2:])
        else:
            flush()
            m = re.match(r"(#+) (.*)", ln)
            if m:
                out.append(f"<h{len(m[1])}>{iso(m[2])}</h{len(m[1])}>")
                if len(m[1]) == 1:
                    out.append("@CHART")
            elif ln:
                out.append(f"<p>{iso(ln)}</p>")
    flush()
    return PAGE.replace("@BODY", "\n".join(out)).replace("@CHART", chart(eq))


def chart(eq):
    if len(eq) < 3:
        return '<div class="card">يظهر المنحنى بعد جلستين من المتابعة.</div>'
    W, H, l, r, t, b = 900, 300, 56, 110, 14, 30
    S = [("1.1", "المقترحة", "s1"), ("1.0", "الحالية", "s2"), ("SPY", "SPY", "s3"), ("S1", "ارتداد الدعم", "s4")]
    V = {k: [float(x[k]) for x in eq] for k, _, _ in S}
    lo, hi = min(map(min, V.values())), max(map(max, V.values()))
    pad = max((hi - lo) * 0.08, 0.002)
    lo, hi = lo - pad, hi + pad
    X = lambda i: l + i * (W - l - r) / (len(eq) - 1)
    Y = lambda v: t + (hi - v) / (hi - lo) * (H - t - b)
    step = next((s for s in (0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5) if (hi - lo) / s <= 6), 1.0)
    g = "".join(f'<line x1="{l}" x2="{W - r}" y1="{Y(k * step):.1f}" y2="{Y(k * step):.1f}" class="{"z" if not k else "g"}"/>'
                f'<text x="{l - 8}" y="{Y(k * step) + 4:.1f}" text-anchor="end">{f"{k * step:+.1%}" if k else "0%"}</text>' for k in range(math.ceil(lo / step), math.floor(hi / step) + 1))
    ends, last = sorted((Y(V[k][-1]), n, k) for k, n, _ in S), -99.0
    for y, n, k in ends:                        # تباعد التسميات إذا تقاربت النهايات
        last = max(y, last + 16)
        g += f'<text x="{W - r + 8}" y="{last + 4:.1f}" class="e">{n} \u2066{V[k][-1]:+.1%}\u2069</text>'
    for k, n, c in S:
        g += f'<polyline class="{c}" points="{" ".join(f"{X(i):.1f},{Y(v):.1f}" for i, v in enumerate(V[k]))}"/>'
    bw = (W - l - r) / (len(eq) - 1)
    g += "".join(f'<rect x="{X(i) - bw / 2:.1f}" y="{t}" width="{bw:.1f}" height="{H - t - b}" class="h"><title>{x["date"]}\nالمقترحة {float(x["1.1"]):+.1%}\nالحالية '
                 f'{float(x["1.0"]):+.1%}\nارتداد الدعم {float(x["S1"]):+.1%}\nSPY {float(x["SPY"]):+.1%}</title></rect>' for i, x in enumerate(eq))
    g += f'<text x="{l}" y="{H - 8}">{eq[0]["date"]}</text><text x="{W - r}" y="{H - 8}" text-anchor="end">{eq[-1]["date"]}</text>'
    key = "".join(f'<span><i class="{c}"></i>{n}</span>' for _, n, c in S)
    return (f'<div class="card"><div class="k"><b>الأثر التراكمي على رأس المال الورقي بعد التكاليف</b>{key}</div>'
            f'<svg viewBox="0 0 {W} {H}" direction="ltr" role="img" aria-label="منحنى المسارات الثلاثة مقابل SPY">{g}</svg></div>')


PAGE = """<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>السجل الأمامي</title><style>
:root{color-scheme:light dark;--bg:#f9f9f9;--sf:#fff;--tx:#191919;--t2:#666;--gr:#e7e7e7;--ax:#c2c2c2;--a:#257de0;--b:#f47230;--c:#00b894;--d:#f2a600}
@media(prefers-color-scheme:dark){:root{--bg:#0b0b0b;--sf:#191919;--tx:#efefef;--t2:#9c9c9c;--gr:#303030;--ax:#474747;--a:#338ced;--b:#e76624;--c:#00a888;--d:#d28e05}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:16px/1.7 "Noto Sans Arabic","Segoe UI",Tahoma,sans-serif}main{max-width:1080px;margin:auto;padding:28px 16px}
h1{font-size:26px;margin:0 0 12px;line-height:1.4}h2{font-size:18px;margin:30px 0 8px}.card{background:var(--sf);border:1px solid var(--gr);border-radius:8px;padding:14px;overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:14px;font-variant-numeric:tabular-nums}th,td{padding:7px 8px;text-align:right;border-bottom:1px solid var(--gr);vertical-align:top}th{color:var(--t2);font-weight:500}
svg{width:100%;min-width:560px;direction:ltr}svg text{font-size:12px;fill:var(--t2)}svg .e{fill:var(--tx)}.g{stroke:var(--gr)}.z{stroke:var(--ax)}polyline{fill:none;stroke-width:2;stroke-linejoin:round}
polyline.s1{stroke:var(--a)}polyline.s2{stroke:var(--b)}polyline.s3{stroke:var(--c)}polyline.s4{stroke:var(--d)}.h{fill:transparent}.h:hover{fill:var(--ax);fill-opacity:.25}
.k{display:flex;flex-wrap:wrap;gap:6px 18px;font-size:14px;margin-bottom:6px}.k i{display:inline-block;width:14px;height:3px;margin-inline-end:6px;vertical-align:middle}i.s1{background:var(--a)}i.s2{background:var(--b)}i.s3{background:var(--c)}i.s4{background:var(--d)}
</style></head><body><main>@BODY</main></body></html>"""


# ---------- الأوامر ----------
def cmd_run(a):
    now = a.now or dt.datetime.now(dt.timezone.utc)
    os.makedirs(a.dir, exist_ok=True)
    cfg = state(a.dir)
    k = {**SETTINGS, **cfg.get("settings", {}), **{x: getattr(a, x) for x in SETTINGS if getattr(a, x) is not None}}
    end = ud.last_session(now)
    spy = series("SPY", end - dt.timedelta(days=700), a.csv_dir)
    if not spy:
        raise ud.SourceError("لا أسعار لصندوق SPY")
    order = [d for d in sorted(spy["at"]) if d <= end]
    if order[-1] < end:
        print(f"تنبيه: إغلاق {end} لم يصل بعد من المصدر. أعد الأمر لاحقاً.", file=sys.stderr)
    done = [D(r["date"]) for r in read(a.dir, "days.csv")]
    new = [d for d in order if d > done[-1]] if done else order[-1:]
    if len(new) > CATCH_UP:
        print(f"تنبيه: فاتت {len(new)} جلسة. تُسجل آخر {CATCH_UP} فقط، والباقي يظهر فجوة في التقرير.", file=sys.stderr)
        new = new[-CATCH_UP:]
    if new:
        done += record(a.dir, new, a, now)
        if not done:
            sys.exit("لم تُسجل أي جلسة، فلم يبدأ السجل.")
    if "last" not in cfg:
        cfg = {"started": str(done[0]), "last": str(done[0]), "goal": GOAL}
    cfg["settings"] = k
    # لا تتقدم المتابعة أبعد من آخر جلسة مسجلة، وإلا ضاع دخول إشاراتها
    days = [d for d in order if D(cfg["last"]) < d <= done[-1]]
    if days:
        advance(a.dir, spy, days, a, k)
        cfg["last"] = str(days[-1])
    state(a.dir, cfg)
    print(report(a.dir, a.html))


def cmd_close(a):
    tr, n = read(a.dir, "trades.csv"), 0
    spy = series("SPY", D(a.date) - dt.timedelta(days=700), a.csv_dir)
    if not spy or D(a.date) not in spy["at"]:
        sys.exit(f"{a.date} ليس يوم تداول.")
    for r in tr:
        if r["symbol"] == a.symbol.upper() and r["status"] == "مفتوحة" and r["entry_date"] <= a.date:
            r.update(status="مغلقة", exit_date=a.date, exit=f"{a.price:.6g}", reason=f"يدوي: {a.reason}", leaving="", mark="", mark_date="",
                     net=f"{net(r, a.price):.5f}", spy=f"{spy_ret(spy, r, D(a.date), False):.5f}")
            n += 1
    if not n:
        sys.exit(f"لا توجد صفقة مفتوحة على {a.symbol.upper()}.")
    write(a.dir, "trades.csv", TRADES, tr)
    print(f"أُغلقت {n} صفقة على {a.symbol.upper()} بسعر {a.price}.")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)

    def base(q):
        q.add_argument("--dir", default=os.environ.get("US_LOG_DIR", "us-trader-log"), help="مجلد السجل. اجعله في مكان دائم")
        q.add_argument("--csv-dir", help="مجلد ملفات SYMBOL.csv بدل الشبكة")
    q = s.add_parser("run")
    base(q)
    q.add_argument("--html")
    q.add_argument("--sah", help="آخر 6 عوائد شهرية لصكوك صح، كما في us-filter")
    q.add_argument("--sah-month")
    q.add_argument("--year", type=int, default=2027)
    q.add_argument("--capital", type=float, help="رأس مال افتراضي بالدولار (20000). لا تكتب رقمك الحقيقي إن كان المستودع عاماً")
    q.add_argument("--fee", type=float, help="عمولة الجهة %% (0.15)")
    q.add_argument("--slippage", type=float, help="انزلاق الجهة %% (0.05)")
    q.add_argument("--min-fee", type=float, help="أدنى عمولة للأمر بالدولار (2)")
    q.set_defaults(fn=cmd_run, shariah=None, audit=None, related=None, now=None)
    q = s.add_parser("report")
    base(q)
    q.add_argument("--html")
    q.set_defaults(fn=lambda a: print(report(a.dir, a.html)))
    q = s.add_parser("close")
    q.add_argument("symbol")
    base(q)
    q.add_argument("--price", type=float, required=True)
    q.add_argument("--date", required=True, metavar="YYYY-MM-DD")
    q.add_argument("--reason", default="شطب أو استحواذ")
    q.set_defaults(fn=cmd_close)
    a = p.parse_args()
    if a.cmd == "run" and a.sah:
        ut.check_sah(p, a)
    try:
        a.fn(a)
    except ud.SourceError as e:
        sys.exit(f"تعذر المصدر: {e}\nلم يتغير السجل بعد آخر جلسة مكتملة. أعد الأمر لاحقاً ولا تتحايل على المصدر.")


if __name__ == "__main__":
    main()
