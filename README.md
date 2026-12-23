# claude-code-project

<div dir="rtl">

## مدرب المضاربة

مهارة لـ Claude. قل لها «ملخص السوق السعودي» فتعطيك السوق ومرشحي المضاربة والاستثمار بأهدافهم. وتختبر السهم على ست استراتيجيات بعد العمولة، وترتب الأسهم بالزخم الشهري، وتفحص السوق بفلتر المؤشر، وتعطي رأياً مع الوقف والكمية. تعليمية وليست توصية مرخصة.

| الملف | ما فيه |
|---|---|
| [المهارة](trading-plugin/skills/trading-coach/SKILL.md) | مسار العمل وقالب الرأي |
| [الاستراتيجيات](trading-plugin/skills/trading-coach/references/strategies.md) | قواعد الدخول والوقف والخروج |
| [قراءة الشارت](trading-plugin/skills/trading-coach/references/chart-reading.md) | المستويات والمؤشرات والشموع والنماذج |
| [المخاطر والخطة](trading-plugin/skills/trading-coach/references/risk-and-plan.md) | حجم الصفقة، دفتر الصفقات، برنامج 12 أسبوعاً |
| [الأدلة والأسواق](trading-plugin/skills/trading-coach/references/evidence-and-markets.md) | نتائج الاختبار وحدوده، وقواعد السوقين |

تحتاج الأداة Python 3 فقط. الأول يعرض أسعار تاسي الآن (متأخرة نحو 15 دقيقة)، والثاني يفحص على السهم الذي تختاره كل شروط الاستراتيجيات الست تلقائياً، ومعها الشروط الأربعة لتاسي (حالة السوق، وقوة السهم، وهدوؤه، والخروج المتأخر)، والثالث يجلب التاريخ اليومي من Yahoo Finance:

</div>

```bash
python3 trading-plugin/skills/trading-coach/scripts/live_prices.py
python3 trading-plugin/skills/trading-coach/scripts/check_stock.py البابطين
python3 trading-plugin/skills/trading-coach/scripts/fetch_prices.py 2222 1120 --out prices/
python3 trading-plugin/skills/trading-coach/scripts/trade_tool.py report prices/2222.csv --name "اسم السهم" --html report.html
python3 trading-plugin/skills/trading-coach/scripts/trade_tool.py momentum prices_folder/ --top 5
python3 trading-plugin/skills/trading-coach/scripts/trade_tool.py index tasi.csv --name "تاسي"
python3 trading-plugin/skills/trading-coach/scripts/tasi_daily.py --html tasi.html  # ملخص السوق السعودي: المضاربة والاستثمار بالأهداف
python3 trading-plugin/skills/trading-coach/scripts/tasi_funnel.py --json tasi-funnel-page/funnel.json  # تصفية السوق كله
```

<div dir="rtl">

## المرجع الأساسي لبنك الدم

مرجع عربي في بنك الدم وطب نقل الدم مع المصطلحات الإنجليزية، ومعه مهارة (Skill) لـ Claude وحاسبة صغيرة.

> ⚠️ **مرجع تعليمي مساعد، وليس بديلًا عن سياسة المنشأة أو المعايير الرسمية.** لا تعتمد عليه وحده في صرف وحدة أو نقل دم لمريض؛ القرار للمختص المفوض.

### حالة التحقق من الأرقام

| العلامة | المعنى |
|---|---|
| ✓ | أيّدته ملخصات نتائج بحث في ديسمبر 2026، دون قراءة الوثائق الأصلية كاملة |
| ◻ | معرفة مهنية عامة لم تُراجع على مصدر؛ راجعها قبل الاستخدام |

ارجع إلى الوثيقة الأصلية قبل نقل أي رقم إلى SOP. لم يُراجع المحتوى من مختص في طب نقل الدم.

### المحتوى

| الملف | ما فيه |
|---|---|
| [المرجع بصيغة PDF](blood-bank-reference.pdf) | المرجع كاملًا للقراءة والطباعة |
| [السيرولوجي](blood-bank-plugin/skills/blood-bank/references/serology.md) | ABO/Rh، حل التعارض، الأجسام المضادة، Panel، DAT، التوافق |
| [المكونات](blood-bank-plugin/skills/blood-bank/references/components.md) | التخزين، الصلاحية، الجرعات، عتبات النقل |
| [المتبرعون](blood-bank-plugin/skills/blood-bank/references/donors.md) | الأهلية، التأجيل، فحوص العدوى |
| [تفاعلات نقل الدم](blood-bank-plugin/skills/blood-bank/references/reactions.md) | الخطوات الفورية، التحقيق، TACO مقابل TRALI |
| [حالات خاصة](blood-bank-plugin/skills/blood-bank/references/special-situations.md) | HDFN وRhIG، النقل الضخم، المنجلية، AIHA |
| [الجودة والمصادر](blood-bank-plugin/skills/blood-bank/references/quality-and-sources.md) | ضبط الجودة، بنية SOP، روابط المصادر |

### التثبيت

**في تطبيق Claude أو claude.ai:** نزّل المستودع من **Code** ثم **Download ZIP**، وفك الضغط. احفظ المجلد `blood-bank-plugin/skills/blood-bank` وحده كملف ZIP جديد، وارفعه من صفحة المهارات (Skills) في الإعدادات.

**في Claude Code** (يعمل للجلسة الحالية، وتعيد الأمر الأخير في كل جلسة):

</div>

```bash
git clone https://github.com/maloo3ook981-coder/claude-code-project.git
cd claude-code-project
claude --plugin-dir ./blood-bank-plugin
```

<div dir="rtl">

### الحاسبة

تحتاج Python 3 فقط. مدخلاتها ونتائجها للمراجعة وليست قرارًا نهائيًا.

</div>

```bash
cd blood-bank-plugin/skills/blood-bank
python3 scripts/bb_calc.py compat --recipient "A neg"
python3 scripts/bb_calc.py rhig --fetal-percent 1.3
python3 scripts/bb_calc.py units --need 2 --negative 0.86 0.74
python3 scripts/bb_calc.py cci --pre 5000 --post 25000 --bsa 1.8 --dose 3.5
python3 scripts/bb_calc.py cryo --weight 70 --hct 30 --current 80 --target 150
python3 scripts/bb_calc.py panel panel.csv
```

<div dir="rtl">

| الأمر | الحساب |
|---|---|
| `compat` | الفصائل المتوافقة للكريات والبلازما |
| `rhig` | جرعات RhIG من فئة 300 ميكروغرام |
| `units` | عدد الوحدات المتوقع تنميطها لإيجاد وحدات سالبة للمستضد |
| `cci` | استجابة الصفائح |
| `cryo` | وحدات Cryo لرفع الفيبرينوجين |
| `panel` | ترتيب مساعد لاحتمالات الجسم المضاد |

ملف `panel.csv` تجهزه أنت: عمود `cell`، ثم أعمدة المستضدات بقيم 1 أو 0، ثم عمود `result` بقيم 0 أو w أو 1 إلى 4.

### إعادة إنشاء PDF

تحتاج الحزمة `markdown` في Python، وPlaywright مع Chromium، وخط Noto Sans Arabic.

</div>

```bash
python3 tools/build_reference_html.py out.html
node tools/html_to_pdf.js "$PWD/out.html" blood-bank-reference.pdf
```

<div dir="rtl">

### الإبلاغ عن خطأ

افتح Issue واذكر الرقم والمصدر الصحيح. **لا تضع أي بيانات مرضى**؛ المستودع عام.

</div>
