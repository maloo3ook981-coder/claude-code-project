#!/usr/bin/env python3
"""مرشحو الملخص: المضاربة بأهدافها، والاستثمار بأسعاره من us-filter، والقرار حين يجتمعان في سهم واحد.

يستدعيه us_daily.py. القواعد كلها في us_trader.py وفي مهارة us-filter، وهنا الجمع والعرض فقط.
"""
import contextlib
import datetime as dt
import io
import json
import os
import re
import types
from concurrent.futures import ThreadPoolExecutor

import us_data as ud
import us_trader as ut

SAH = os.path.join(ud.HERE, "..", "assets", "sah.json")
MANUAL = ("الشرعية من قائمتين", "رأي المراجع", "الأطراف")     # ما لا تعرفه الأداة ويتحقق منه Claude بالبحث
OUT = ("المالية", "العقار")                                     # خارج us-filter، ولها معايير منفصلة
# نشاط لا تراه النسب المالية. القائمة للتنبيه وليست حكماً ولا حصراً، فغياب السهم منها لا يعني أن نشاطه مباح
ACTIVITY = {**dict.fromkeys("LMT GD NOC RTX LHX HII BA TXT AXON".split(), "أسلحة"), **dict.fromkeys("STZ BF.B TAP".split(), "خمور"), **dict.fromkeys("PM MO".split(), "تبغ"),
            **dict.fromkeys("LVS WYNN MGM DKNG".split(), "قمار"), **dict.fromkeys("HLT MAR HST".split(), "فنادق"), **dict.fromkeys("LYV NFLX DIS WBD PSKY FOXA FOX TKO SPOT".split(), "ترفيه")}
CLOSE = 0.02                                                    # أقل من هذه المسافة عن خط الخروج قد يُخرج الصفقة من أول يوم
N = lambda x: "–" if x is None else f"{x:,.2f}"
W = lambda x, c: "–" if x is None else f"{x:,.2f} ({x / c - 1:+.1%})".replace("-", "−")


def sah(a):
    """يملأ a.sah من الملف المرفق إن لم يُمرر. يعيد سبب التوقف، أو None إن كان العائد صالحاً. العائد القديم يحرّك كل الأسعار فلا يُستخدم."""
    if not a.sah:
        try:
            with open(SAH, encoding="utf-8") as fh:
                j = json.load(fh)
            a.sah, a.sah_month = ",".join(map(str, j["rates"])), j["month"]
        except (OSError, KeyError, ValueError) as e:
            return f"تعذرت قراءة assets/sah.json ({e})"
    bad = []
    try:
        [float(x) for x in a.sah.split(",")]
        ut.check_sah(types.SimpleNamespace(error=bad.append), a)
    except (ValueError, TypeError, AttributeError) as e:
        bad.append(str(e))
    return f"{bad[0]}. ابحث عن آخر 6 عوائد ومررها بـ--sah و--sah-month" if bad else None


def invest(uf, a):
    """يشغّل غربلة us-filter نفسها ويلتقط نتائجها بدل نسخ شروطها هنا.
    (من اجتاز الأرقام، قائمة المتابعة، سطر المراحل، سبب التعذر)."""
    got, buf, old = [], io.StringIO(), uf.show
    uf.show, uf.MAX_AGE = lambda d, r: got.append((d, r)), 3 * 3600
    ns = types.SimpleNamespace(cache=ut.FILTER_CACHE, year=a.year)
    try:
        with contextlib.redirect_stdout(buf):
            uf.screen(ns, [float(x) for x in a.sah.split(",")])
    except (uf.Blocked, SystemExit, LookupError, TypeError, ValueError) as e:
        return [], [], "", f"تعذرت غربلة الاستثمار: {e}"
    finally:
        uf.show, uf.MAX_AGE = old, 600              # بعدها أسعار لا يزيد عمرها عن 10 دقائق
    text = buf.getvalue()
    watch = [p for p in (ln.split(" | ") for ln in text.split("# متابعة على الورق")[-1].splitlines()) if len(p) == 6]
    stage = next((ln for ln in text.splitlines() if ln.startswith("المؤشر ")), "")
    fresh = lambda p: refresh(uf, p, a)
    with ThreadPoolExecutor(4) as ex:
        return list(ex.map(fresh, got)), watch, stage, None


def refresh(uf, pair, a):
    """يعيد قراءة المرشح إن كانت صفحاته أقدم من 10 دقائق، فالغربلة تقبل صفحات عمرها 3 ساعات."""
    try:
        d = uf.load(pair[0]["ticker"], ut.FILTER_CACHE, a.year)
        uf.load_quarters(d, ut.FILTER_CACHE)
        return d, uf.evaluate(d, [float(x) for x in a.sah.split(",")])
    except (uf.Blocked, LookupError, TypeError, ValueError, ZeroDivisionError):
        return pair


def decide(s, g, f):
    """(ترتيب العرض، القرار) من جدول «الجمع مع us-filter» في SKILL.md. كلها ورقية حتى يجتاز السجل الأمامي معياره."""
    if g in OUT:
        return 3, "ورقية فقط: القطاع خارج الفلتر"
    if f is None:
        return 4, "لم يُفحص، فلا قرار"
    if f["hard"]:
        return 9, "🚫 ممنوع استثماراً ومضاربة"
    if s in ACTIVITY:
        return 5, f"توقف: النشاط ({ACTIVITY[s]}) يحتاج حكماً شرعياً أولاً"
    return {"جاهز": (0, "الأقوى: القيمة والتوقيت معاً"), "انتظار": (0, "الأقوى: القيمة والتوقيت معاً"),
            "معلّق": (1, "أكمل التحقق أولاً"), "مراجعة": (2, "مضاربة ورقية فقط، ولا تتحول إلى استثمار")}.get(
                f["cls"], (3, "ورقية فقط: راسب استثمارياً"))


def trades(z, a, uf):
    """المرشحون للمضاربة مع أهدافهم ونتيجة الفلتر، والأقوى أولاً والممنوع أخيراً."""
    L = [(r, max(r["sig"], key=r["sig"].get), max(r["sig"].values())) for r in z["ready"]]
    L += [(r, None, r["x"]["sup"]) for r in z["sup"] if not r["sig"]]
    todo = lambda x: (None, "") if x[0]["g"] in OUT or not uf else ut.fundamentals(x[0]["s"], a, uf)
    with ThreadPoolExecutor(4) as ex:
        F = list(ex.map(todo, L))
    out = []
    for (r, k, stop), (f, err) in zip(L, F):
        rank, what = decide(r["s"], r["g"], f)
        out.append({"r": r, "k": k, "f": f, "err": err, "rank": rank, "what": what, **ut.aims(r["q"]["c"], stop, k, r["x"])})
    return sorted(out, key=lambda x: (x["rank"], x["k"] is None, -x["r"]["q"]["mom"]))


def tables(z, a):
    """جداول الأقسام الأربعة وملاحظاتها، بصيغة us_daily: (عنوان، رؤوس، صفوف)."""
    why = "أُوقف بـ--no-filter" if a.no_filter else sah(a)
    uf = None if why else ut.load_filter()
    why = why or (None if uf else "مهارة us-filter غير موجودة في هذه البيئة")
    near, watch, stage, err = invest(uf, a) if uf else ([], [], "", why)
    X = trades(z, a, uf)
    sig = {x["r"]["s"] for x in X}
    label = lambda x: "، ".join(ut.NAMES[k] for k in x["r"]["sig"]) or "ارتداد من دعم أفقي (تجريبي)"
    mark = lambda x: "🚫 " if x["rank"] == 9 else "⚠️ " if x["r"]["s"] in ACTIVITY else ""      # في الجدولين، فقد يُقرأ جدول الأهداف وحده
    A = [[f"{mark(x)}{x['r']['s']} {x['r']['n']}", label(x), N(x["r"]["q"]["c"]), W(x["stop"], x["r"]["q"]["c"]), W(x["res"], x["r"]["q"]["c"]), W(x["t2"], x["r"]["q"]["c"]),
          W(x["t3"], x["r"]["q"]["c"]), f"{x['hit']:.0%}" if x["hit"] else "–", x["old"], N(x["r"]["q"]["s100"])] for x in X]

    def verdict(x):
        if x["r"]["g"] in OUT:
            return "خارج الفلتر"
        if x["f"] and x["f"]["cls"] == "استبعاد":
            f = x["f"]["hard"] + x["f"]["soft"]
            return "استبعاد: " + "، ".join(f[:3]) + (f"، و{len(f) - 3} غيرها" if len(f) > 3 else "")
        return x["f"]["text"].split("، ومعه")[0].replace("الشرعية من قائمتين، رأي المراجع والرقابة الداخلية، الأطراف ذات العلاقة", "ينقصه التحقق اليدوي") if x["f"] else "لم يُفحص"
    over = lambda f: "لم تُحسب" if not f or f.get("over") is None else "تجاوز: " + "، ".join(f["over"]) if f["over"] else "ضمن الحدود"
    flag = lambda s: f" ⚠️ نشاط: {ACTIVITY[s]}" if s in ACTIVITY else ""
    B = [[mark(x) + x["r"]["s"], x["r"]["g"], verdict(x), over(x["f"]) + flag(x["r"]["s"]), N(((x["f"] or {}).get("prices") or {}).get("أقصى دخول")), x["what"], x["r"]["ed"]] for x in X]

    C = []
    for d, r in sorted(near, key=lambda p: (bool(p[1]["review"]), -(p[1]["prices"] or {}).get("العائد %", 0))):
        p, left = r["prices"] or {}, [x for x in r["pending"] if not x.startswith(MANUAL)]
        cls = r["result"].split("، ومعه")[0] if r["review"] or left or r["fails"] else "اجتاز الأرقام" + ("، على المتوسط فقط (انتظار)" if r["wait"] else "") + "، وبقي التحقق اليدوي"
        buy, top = p.get("الشراء المستهدف"), p.get("أقصى دخول")
        act = ("لا شراء" if r["review"] or left or r["fails"] or not buy else "السعر مناسب، وأكمل التحقق قبل الشراء" if d["price"] <= buy else
               "انتظر نزوله إلى سعر الشراء" if d["price"] <= top else "أعلى من أقصى دخول")
        C.append([f"{d['ticker']} {d['name']}", cls + flag(d["ticker"]), N(d["price"]), W(buy, d["price"]), N(top), W(p.get("مراجعة البيع"), d["price"]), f"{p['العائد %']:.2f}% / {p['المطلوب %']:.2f}%" if p else "–",
                  "، ".join(r["warns"]) or "لا يوجد", "نعم" if d["ticker"] in sig else "لا", act])
    D = [[w[0] + flag(w[0].split()[0]), w[1].replace(" $", ""), w[2], w[3].replace("ضمني ", ""), re.sub(r"^مسار النمو: ", "", w[5]), "نعم" if w[0].split()[0] in sig else "لا"] for w in watch]
    if err:                                     # حتى لا تُقرأ القائمة الفارغة على أنها «لا يوجد مرشح»
        C, D = [["لم يعمل هذا المسار", "انظر الملاحظة"] + ["–"] * 8], [["لم يعمل هذا المسار"] + ["–"] * 5]
    T = [("مرشحو المضاربة: الدخول والوقف والأهداف", ["السهم", "الإشارة", "الدخول المرجعي $", "الوقف $", "أقرب مقاومة $", "هدف 2R $", "هدف 3R $", "بلوغ 2R تاريخياً", "خروج الاستراتيجية الأصلي", "خروج الخطة تحت $"], A),
         ("مرشحو المضاربة مع فلتر الاستثمار", ["السهم", "القطاع", "us-filter", "النسب الشرعية المحسوبة", "أقصى دخول استثماري $", "القرار", "النتائج"], B),
         ("مرشحو الاستثمار: أسعار الشراء والأهداف", ["السهم", "الحالة", "السعر $", "الشراء المستهدف $", "أقصى دخول $", "مراجعة البيع (الهدف) $", "العائد / المطلوب", "تحذيرات", "إشارة مضاربة", "ماذا تفعل"], C),
         ("متابعة استثمارية على الورق (السعر هو المانع)", ["السهم", "السعر $", "المانع", "العائد الضمني", "مسار النمو التجريبي", "إشارة مضاربة"], D)]
    notes = [f"مسار الاستثمار لم يعمل، وقائمته الفارغة هنا ليست نتيجة: {err}."] if err else [f"مراحل فلتر الاستثمار: {stage}. «صح» {a.sah.split(',')[-1]}% لشهر {a.sah_month}."]
    if not err:
        both = [d["ticker"] for d, r in near if d["ticker"] in sig and not r["review"] and not r["fails"]]
        dear = [w[0].split()[0] for w in watch if w[0].split()[0] in sig]
        notes.append("مرشح للاستثمار وعليه إشارة مضاربة: " + ("، ".join(both) or "لا يوجد، وهذا معتاد لأن الفلتر يبحث عن الرخيص والإشارات عن القوي") + "."
                     + (f" وعليها إشارة وقوائمها جيدة لكن سعرها فوق سعر الاستثمار: {'، '.join(dear)}." if dear else ""))
    tight = [x["r"]["s"] for x in X if x["r"]["q"]["c"] / x["r"]["q"]["s100"] - 1 < CLOSE]
    if any(x["rank"] in (5, 9) for x in X):
        notes.append("🚫 رسوب شرعي أو رقابي، فلا يُشترى ولو كانت له أهداف. ⚠️ نشاط يحتاج حكماً شرعياً. غياب العلامة لا يعني أن السهم متوافق.")
    if tight:
        notes.append(f"قريبة من خط الخروج بأقل من {CLOSE:.0%}، فقد تخرج من أول يوم هابط: {'، '.join(tight)}.")
    if near:
        notes.append(f"أسعار الاستثمار وقتها {near[0][0].get('stamp') or near[0][0].get('date')}، وأسعار المضاربة على إغلاق {z['day']}." + (" السوق مفتوح، فسعر الاستثمار متحرك." if ud.clock()["state"] == "مفتوح" else ""))
    notes.append("هدفا 2R و3R للمتابعة وليسا أمر بيع: في اختبار 2006–2026 خفض البيع عند 2R متوسط الصفقة من +2.2% إلى +0.6%. الخروج بإغلاق تحت متوسط 100 أو عند الوقف. الأرقام من سعر الإغلاق، فإن افتتح السهم بعيداً عنه فالهدف = سعر الدخول الفعلي + ضعف المسافة إلى الوقف.")
    notes.append("«مراجعة البيع» في الاستثمار تعني إعادة تقييم الشركة عند ذلك السعر، وليست توقعاً لوصوله.")
    return T, notes
