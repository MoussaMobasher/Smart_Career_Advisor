# تقرير مشروع التخرّج — Smart Career Advisor
# Career Intelligence & Skill Assessment Platform

> **التاريخ:** 2026-12-21 · **الحالة:** المراحل P0–P11 مكتملة · **الاختبارات:** 246/246 ناجحة
> **مستودع:** `github.com/MoussaMobasher/Smart_Career_Advisor` · آخر commit: `f07a505`

---

## 1. ملخص المشروع

بدأ المشروع نظام توصية وظيفية تقليديًا (Skill-based job recommendation)، وتطور إلى
**منصة ذكاء مهاري وتقييم مهارات** متكاملة قابلة للدفاع الأكاديمي:

**اختبار قائم على الأدلة → ملف مهاري مُقاس → مسارات مهنية → سيرة ذاتية → وظائف حقيقية**

| الخاصية | الوصف |
|---|---|
| **الدليل أولًا** | كل مستوى مهاري يُشتق من إجابات مخزنة وقابلة للتتبع (`assessment_evidence`)، وليس من تقرير ذاتي |
| **التقييم حتمي** | الذكاء الاصطناعي **لا يملك قرار الكفاءة أبدًا** — الـ grading والـ scoring كود deterministic بإصدار موثّق (`rule_v1`, `agent_rule_v1`, `cv_rule_v1`) |
| **حوكمة AI** | أي نص ينتجه LLM يبدأ `validation_status=draft` حتى مراجعة بشرية؛ الفشل يعود للقالب مع تسجيل السبب |
| **قابلية إعادة الإنتاج** | ترحيلات مرقّمة idempotent، بنك أسئلة كملف JSON مُراجَع، اختبارات 246 تغطي كل قاعدة |

---

## 2. المنهجية (القواعد التي لا تُكسر)

1. **لا اختراع:** لا بيانات، لا نتائج بحث، لا وظائف، لا ادعاءات علمية غير موثقة.
2. **فصل الصلاحيات:** المحرك الحتمي يقرر — الـ LLM يعيد صياغة السرد فقط.
3. **الأدلة تهزم التقرير الذاتي:** مهارة مُقاسة تحلّ محل ادعاء الطالب في كل العروض.
4. **`insufficient_evidence` لا يُطالَب به:** غياب الدليل يُعرض كغياب، لا كمستوى.
5. **لا تراجع للبيانات القديمة:** جدول `assessments` الأصلي لم يُمَس (62 تقييمًا كما هي).
6. **بوابة موافقة بشرية:** بنك الأسئلة يبدأ `draft` ولا يُعتمد إلا بعد مراجعة آلية + بشرية.
7. **حدود صريحة:** ما لا يعرفه النظام يُقال عنه إنه لا يعرفه (SOURCES.md §5).

---

## 3. البنية المعمارية

```mermaid
flowchart TB
    UI["app.py — Streamlit UI (ar/en RTL)"] --> SVC["CareerService — facade رقيق"]
    SVC --> ASSESS["src/assessment.py — محرك الجلسات P4"]
    SVC --> SCORE["src/scoring.py — rule_v1 P6"]
    SVC --> CV["src/cv_builder.py — P9"]
    SVC --> CAREER["src/career.py — جسر الكفاءة P8"]
    SVC --> JOBS["src/job_integration.py — P10"]
    ASSESS --> SANDBOX["src/sandbox.py — تنفيذ معزول P5"]
    ASSESS --> BANK[("questions / session_questions<br/>31 معتمد")]
    SCORE --> EV[("assessment_evidence<br/>skill_proficiency")]
    CV --> CVDB[("cv_documents P9")]
    CAREER --> ONET[("O*NET 31.1 CSVs +<br/>occupation_mapping.csv")]
    JOBS --> ONET
    AGENT["src/agent.py — مستشار P7"] --> EV
    AGENT --> AI[("ai_artifacts P7")]
    LEGACY["src/recommender.py — التوصية الأساسية"] --> MODEL[("model.joblib<br/>LogReg 0.746")]
    SVC --> LEGACY
    DB[("SQLite — migrations 001–004<br/>25 جدولًا · integrity ok")]
```

**الطبقات:** واجهة (`app.py`) → خدمة (`services.py`) → محركات (`assessment/scoring/cv_builder/agent/career/job_integration`) → تخزين (`database.py` + `migrations/`) → بيانات خارجية (`data/external/onet/`).

---

## 4. المراحل المنفذة (P0–P11)

| # | المرحلة | المُسلَّم | commit | اختبارات |
|---|---|---|---|---|
| P0 | إعادة تدريب النموذج | 5-fold StratifiedGroupKFold — **LogReg acc=0.746±0.005** | (مسبق) | — |
| P1 | Skill Competency Framework | O*NET 31.1 (4 ملفات) + خريطة 30 مهنة + توثيق مصادر | `2361a36` | ✅ |
| P2 | بنية البيانات | مُشغّل ترحيلات مرقّم idempotent + جداول `test_*` | `5fa5d07` | ✅ |
| P3 | بنك الأسئلة | إطار PY-01..PY-09 (9 فروع) + 27 سؤالًا seed | `c1a3ff3` | ✅ |
| P4 | محرك التقييم | دورة الجلسات + grading حتمي + أثر إثبات | `e2cd0ff` | ✅ |
| P5 | التنفيذ المعزول | sandbox (عملية منفصلة/timeout/ميزانية مخرجات) + `coding`/`debug` → 31 سؤالًا | `d8bb2b6` | 105 |
| P6 | درجة الكفاءة | `rule_v1` (شرائط دقة + سقف صعوبة + أرضية تغطية) + تكيّفي قواعدي | `1edf6c7` | 128 |
| P7 | وكيل المستشار | توصيات من الأدلة + `ai_artifacts` + LLM اختياري (draft) | `beac743` | 153 |
| P8 | الذكاء المهني | جسر الكفاءة → التوصية + إثراء O*NET | `9db4f54` | 176 |
| P9 | CV Builder | سيرة ذاتية ثنائية اللغة من الأدلة + `cv_documents` | `cdba7fa` | 200 |
| P10 | Job Integration | مهام/مهارات أساسية/فجوة أدوات من O*NET | `f835e93` | 215 |
| P1 | بوابة المراجعة | `src/review.py` فحص ذاتي (تنفيذ فعلي للمفتاح) + **اعتماد 31/31** | `382f503` `abd80f4` | 233 |
| P11 | طبقة الـ UI | صفحة اختبار + ملف مُقاس + CV + ملخص مهنة (ar/en) | `f07a505` | **246** |

**الأرقام:** 16 commit · 59 ملفًا مُتعهَّدًا · ~4,037 سطر في `src/` · 12 ملف اختبار · 4 ترحيلات · 25 جدولًا.

---

## 5. الأدلة والبيانات

| المصدر | الاستخدام | الحالة |
|---|---|---|
| **O*NET 31.1** (4 CSVs) | الإطار الوظيفي، الوصف، المهام، المهارات، الأدوات | ✅ محلي + SHA-256 في `SOURCES.md` |
| **occupation_mapping.csv** | ربط 30 عنوانًا بـ O*NET-SOC | ✅ ثابت ومُراجَع |
| **Kaggle LinkedIn** | بيانات الوظائف (توزيع الفئات) | ⚠️ الترخيص غير مُتحقَّق منه (A2) |
| **ESCO v1.2.1** | مفاهيم مهارية أوروبية | ⏳ بانتظار تحميل يدوي (لا يعطّل شيئًا) |

**حدود موثقة (`SOURCES.md §5`):** لا فيدي وظائف مباشر · O*NET استخدام offline حرفي · "المطلوب" = أعلام O*NET نفسها · مطابقة الفجوة بالاسم الحرفي فقط (`MySQL` لا يُرضي `sql`) · لا ESCO بعد.

---

## 6. بنك الأسئلة (بعد الاعتماد)

- **31 سؤالًا معتمدًا** (2026-12-21): `mcq` 13 · `code_output` 14 · `coding` 3 · `debug` 1
- الصعوبة: d1=8 · d2=8 · d3=11 · d4=4 — تغطي PY-01..PY-09 كاملة
- **بوابة المراجعة:** `python -m src.review` يفحص ذاتيًا —
  - `mcq`: مفتاح الإجابة يمر بـ `grade_mcq`
  - `code_output`: **يُنفّذ الكود فعليًا** ويقارن المخرجات الحقيقية بالمتوقعة
  - `coding`/`debug`: المرجع يمر بكل اختباراته الخفية
  - النتيجة على القاعدة الحقيقية: **31/31 بدون أي مشكلة** ثم موافقة بشرية → `--approve`
- محاولة واحدة لكل سؤال · الأسئلة المخدَّمة من المعتمدين فقط · الإجابة الصحيحة تُكشف بعد التسليم

---

## 7. واجهة الاستخدام (P11)

1. **اختبار المهارات:** intro → quiz → done · الأنواع الأربعة · محاولة واحدة · متابعة بعد المغادرة · نمط ثابت/تكيّفي · شاشة نتيجة بجدول أداء الفروع.
2. **النتائج:** ملف مُقاس (مستوى + درجة + ثقة + تغطية + عدّادات أدلة) + **سيرة ذاتية** (ar/en، معاينة، تنزيل).
3. **المسارات:** إثراء O*NET + **ملخص المهنة** (مهام/مهارات/فجوة الأدوات).
4. **التحقق:** كل الصفحات عبر `streamlit.testing` بلا استثناء + جلسة **31 سؤالًا تفاعلية كاملة** عبر الـ widgets الفعلية (طالب مؤقت، القاعدة عادت baseline).

---

## 8. اختبارات الجودة — 246/246

| المجموعة | تغطي |
|---|---|
| `test_question_bank` | تحقق الـ payload لكل نوع + idempotency |
| `test_migrations` | ترحيلات + cascade الحذف |
| `test_assessment` | دورة الجلسات + الأثر + التخفي |
| `test_sandbox` | العزل/timeout/ميزانية المخرجات |
| `test_scoring` | كل قواعد `rule_v1` + التكيّفي + حدود الصدق |
| `test_agent` | الحواجز: LLM لا يكتب في الأدلة، draft عند التوليد |
| `test_career` | الجسر، `LEVEL_TO_SCALE` (لا5 أبدًا)، الإثراء الإضافي |
| `test_cv_builder` | الأرقام تطابق DB، لا اختراع، حماية الملكية |
| `test_job_integration` | مطابقة حرفية، قارئ fixture، O*NET الحقيقي |
| `test_review` | الفحص الذاتي + الرفض عند أي مشكلة |
| `test_ui_facade` | واجهة الخدمة: تغليف الأخطاء + عدم الكتابة |

**تشغيل:** `python -m unittest discover -s tests -t . -v`

---

## 9. الحدود الصادقة (ما لا يدّعيه النظام)

1. **الـ sandbox ليس حدًا أمنيًا ضد الكود الخبيث** (بلا Job Object على Windows) — مُوثّق في وحدة المصدر.
2. **التكيّفي قواعدي بسيط (±1) وليس IRT** — مُعلن بوضوح.
3. **كل عتبات `rule_v1` تجريبية** وتنتظر calibration (P13).
4. **لا LLM موصول (A5)** — كل شيء يعمل بالقوالب؛ الاختيار يُحسّن السرد فقط.
5. **`practical`/`scenario` بلا graders** — لا تُخدَم حتى تُبنى.
6. **نص الأسئلة إنجليزي** (المحتوى المُولَّد يبدأ draft) — الترجمة بانتظار المراجعة.
7. **بيانات الوظائف من لقطة Kaggle** (A2) — ليست فيدي مباشر.

---

## 10. التشغيل

```powershell
python -m pip install -r requirements.txt   # المكتبات
python run_pipeline.py                      # تنظيف + تدريب النموذج
python -m src.migrations                    # ترحيلات القاعدة (idempotent)
python -m src.seed                          # بنك الأسئلة (لا يعتمده)
python -m src.review                        # مراجعة ذاتية الفحص
python -m src.review --approve              # الاعتماد (بعد المراجعة البشرية)
python -m streamlit run app.py              # التطبيق
python -m unittest discover -s tests -t .   # 246 اختبار
```

---

## 11. الملفات الرئيسية

```
app.py                     واجهة Streamlit (P11)
config.py                  المسارات والحدود
migrations/001..004        ترحيلات SQLite
seeds/python_framework_v1.json   31 سؤالًا (مُراجَع ومعتمد)
src/assessment.py          محرك الجلسات + graders
src/sandbox.py             تنفيذ معزول
src/scoring.py             rule_v1 + adaptive
src/agent.py               وكيل مستند للأدلة
src/career.py              جسر الكفاءة + O*NET enrichment
src/job_integration.py     مهام/مهارات/فجوة
src/cv_builder.py          سيرة ذاتية من الأدلة
src/review.py              بوابة المراجعة والاعتماد
src/services.py            facade الخدمة
docs/research/SOURCES.md   سجل المصادر والحدود
docs/research/COMPETENCY_FRAMEWORK.md   سجل التنفيذ بالمراحل
```

---

## 12. البنود المفتوحة

| البند | الأثر | الخطوة |
|---|---|---|
| A2: ترخيص Kaggle | يمنع النشر العام للبيانات | التحقق وتسجيل الترخيص |
| A5: مزوّد LLM | يُحسّن سرد الوكيل/الـ CV فقط | اختيار مزوّد → كل شيء يبدأ draft |
| ESCO | إثراء مفاهيم مهارية | تحميل يدوي + تسجيل الهشات |
| P13: calibration | معايرة عتبات `rule_v1` | بيانات تقييم موسّعة |
| graders لـ practical/scenario | توسيع بنك الأسئلة | بناء rubric graders |
| ترجمة الأسئلة | تجربة عربية كاملة | مراجعة بشرية للترجمة |
| UI لبوابة المراجعة | العرض بدل CLI | صفحة admin |
| CV → PDF | تصدير رسمي | ربط `report_pdf.py` |
| صفحة الوكيل | عرض توصيات P7 | صفحة جديدة |
