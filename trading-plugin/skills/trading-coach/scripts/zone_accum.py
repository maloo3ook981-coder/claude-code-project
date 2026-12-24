"""صفوف «أفضل مناطق الشراء والبيع» لمسار التجميع، من results.json الذي يكتبه مسح التجميع.

  python3 zone_accum.py hunt/results.json 2026-12-27

لا صف لسهم لم تكتمل شرعيته، ولا لاختراق فات موعد دخوله. رمز الخروج 3: الملف ليس لليوم المطلوب.
"""
import json
import sys

import zones

LABEL = {"break": "", "near": "على وشك الاختراق", "mature": "تجميع ناضج"}


def rows(data, most=6):
    out = []
    for s, x in data["stocks"].items():
        if x.get("legal") is not True or x["stage"] not in LABEL or not x.get("plan"):
            continue
        p, live = x["plan"], x["stage"] == "break"
        z = zones.trade(x["c"], p["entry"], p["stop"], None, live, "" if live else f"{LABEL[x['stage']]}، وتحتاج حجم التأكيد", p["max"])
        if z:
            out.append((list(LABEL).index(x["stage"]), p["entry"] / x["c"], zones.row(f"{x['name']} {s}", "تجميع", z)))
    return [r for *_, r in sorted(out, key=lambda q: q[:2])[:most]]


def main():
    with open(sys.argv[1], encoding="utf-8") as fh:
        data = json.load(fh)
    if len(sys.argv) > 2 and data["date"] != sys.argv[2]:
        print(f"نتيجة التجميع لجلسة {data['date']} وليست {sys.argv[2]}")
        sys.exit(3)
    T = rows(data)
    print("| " + " | ".join(zones.HEAD) + " |\n" + "|---" * len(zones.HEAD) + "|\n" + "\n".join("| " + " | ".join(r) + " |" for r in T) if T else "لا سهم متوافق في مسار التجميع اليوم، وهذه نتيجة صحيحة.")


if __name__ == "__main__":
    main()
