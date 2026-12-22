"""Build the Arabic reference as HTML. Needs: pip install markdown, Noto Sans Arabic font.

Usage: python3 tools/build_reference_html.py out.html && node tools/html_to_pdf.js "$PWD/out.html" blood-bank-reference.pdf
"""
import pathlib,re,sys
import markdown
R=str(pathlib.Path(__file__).resolve().parent.parent/'blood-bank-plugin/skills/blood-bank/references')+'/'
extra='''# المعادلات الحسابية
| الحساب | المعادلة |
|---|---|
| جرعات RhIG (‏300 µg) | (% الخلايا الجنينية × 50) ÷ 30، قرّب لأقرب عدد صحيح ثم +1 |
| عدد الوحدات المطلوب تنميطها | العدد المطلوب ÷ حاصل ضرب نسب السالب لكل مستضد |
| CCI | (العد بعد − العد قبل) × مساحة الجسم م² ÷ عدد الصفائح المنقولة (×10¹¹) |
| حجم البلازما (مل) | الوزن × 70 × <bdi dir="ltr">(1 − Hct)</bdi>، وHct ككسر مثل 0.30 |
| وحدات Cryo | (الهدف − الحالي mg/dL) × حجم البلازما ÷ 100 ÷ 250 |

مثال: خلايا جنينية 1.3% ← 65 مل ← 2.17 ← 2 ثم +1 = 3 جرعات.
'''
parts=[open(R+f+'.md',encoding='utf-8').read() for f in ('serology','components','donors','reactions','special-situations','quality-and-sources')]
parts.insert(5,extra)
h=''
N=r'\d+(?:[.,]\d+)*[⁰¹²³⁴⁵⁶⁷⁸⁹]*'
OP=r'(?:(?:&lt;|&gt;|[±+−])\s?)'
P=re.compile(r'(?<![A-Za-z\d.\-/])'+OP+'*'+N+r'(?:(?:\s?×\s?|[–:/\-−])'+OP+'?'+N+r')*(?:[+%°])?(?:\s(?:g/dL|mg/dL|mg|µg|IU|Gy)(?![A-Za-z]))?(?![A-Za-z\d])|(?<![A-Za-z\d])[A-Za-z]+\d?\+(?![A-Za-z\d])')
def fix(b):
    b=re.sub(r'\u200f|\u200e','',b); o=[]; skip=False
    for s in re.split(r'(<[^>]+>)',b):
        if s.startswith('<'):
            if s.startswith('<a '): skip=True
            if s=='</a>': skip=False
        elif not skip:
            s=re.sub(r'≤\s*(−\d+)°م',r'\1°م أو أبرد',s)
            for a,w in (('&lt;','أقل من '),('&gt;','أكثر من '),('≥','لا يقل عن '),('≤','لا يزيد على '),('~','نحو ')): s=re.sub(re.escape(a)+r'\s*(?=[\d−])',w,s)
            s=P.sub(lambda m:m[0] if re.fullmatch(r'[\d.,]+',m[0]) else '<bdi dir="ltr">'+m[0]+'</bdi>',s).replace('←','\u200f←\u200f')
        o.append(s)
    return ''.join(o)
for p in parts:
    # blank line before lists/tables so the parser recognises them
    out=[];prev=''
    for l in p.split('\n'):
        kind=lambda x:'t' if x.startswith('|') else 'l' if re.match(r'(- |\d+\. )',x) else 'p'
        if l and prev and kind(l)!=kind(prev): out.append('')
        out.append(l);prev=l
    b=markdown.markdown('\n'.join(out),extensions=['tables'])
    b=re.sub(r'(?<!["\'>])(https?://[^\s<)]+)',r'<a href="\1" dir="ltr">\1</a>',b)
    b=fix(b)
    h+='<section>'+b+'</section>'
css='''@page{size:A4;margin:14mm 12mm}body{font-family:"Noto Sans Arabic","Noto Sans","Noto Sans Symbols2","Noto Sans Math","DejaVu Sans",sans-serif;font-size:11.5pt;line-height:1.55;color:#1b1b1b}
section{break-before:page}h1{color:#9b1c2e;font-size:21pt;border-bottom:2px solid #9b1c2e;padding-bottom:4px}h2{color:#9b1c2e;font-size:15pt}h3{font-size:12.5pt}h2,h3{break-after:avoid}
table{border-collapse:collapse;width:100%;margin:8px 0;font-size:10.5pt}th,td{border:1px solid #c9c2c2;padding:4px 7px;text-align:right;vertical-align:top}th{background:#f6e9eb}tr{break-inside:avoid}thead{display:table-header-group}
a{word-break:break-all;font-size:9pt}bdi{white-space:nowrap}.c{padding-top:50mm;text-align:center}.c h1{font-size:32pt;border:0}.n{text-align:right;background:#f6e9eb;padding:10px 18px;margin-top:14mm}'''
cover='''<div class="c"><h1>المرجع الأساسي لبنك الدم</h1><p>السيرولوجي، المكونات، المتبرعون، التفاعلات، الحالات الخاصة، الحسابات، الجودة</p><p>ديسمبر 2026</p>
<div class="n"><p><b>قبل الاستخدام</b></p><p>✓ رقم أيّدته ملخصات بحث حديثة. ◻ معرفة مهنية عامة لم تُراجع على النص الأصلي.</p><p>مرجع تعليمي مساعد. القرار لمريض بعينه للمختص المفوض وفق سياسة المنشأة، وراجع الوثيقة الأصلية قبل اعتماد أي رقم في SOP.</p></div></div>'''
open(sys.argv[1],'w',encoding='utf-8').write(f'<!doctype html><html lang="ar" dir="rtl"><meta charset="utf-8"><title>المرجع الأساسي لبنك الدم</title><style>{css}</style><body>{cover}{h}</body></html>')
