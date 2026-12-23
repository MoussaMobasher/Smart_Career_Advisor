# Smart Career Advisor

نظام **ذكاء مهاري وتقييم مهارات** (Career Intelligence & Skill Assessment Platform):
اختبار قائم على الأدلة → ملف مهاري مُقاس → مسارات مهنية → سيرة ذاتية → وظائف حقيقية.
(يضم أيضًا نظام التوصية الوظيفية الأصلي: أفضل 3 وظائف حسب المهارات والاهتمامات والتخصص.)

**تقرير مشروع التخرّج الكامل:** [`docs/GRADUATION_REPORT.md`](docs/GRADUATION_REPORT.md)

## التشغيل على Windows (VS Code)

1. افتح المجلد في VS Code، وافتح Terminal.
2. ثبّت المكتبات (مرة واحدة):
   `python -m pip install -r requirements.txt`
3. **حط ملف الـ Dataset الحقيقي (CSV) في `data\raw\`** (التفاصيل تحت).
4. جهّز البيانات وفعّل التدريب:
   `python run_pipeline.py`
5. جهّز قاعدة المنصة:
   `python -m src.migrations` (ترحيلات idempotent) ثم `python -m src.seed` (بنك الأسئلة، **لا يعتمده**)
6. راجع واعتمد الأسئلة (بوابة مراجعة بشرية):
   `python -m src.review` → اقرأ المخرجات → `python -m src.review --approve`
   (اختياري) تقرير معايرة العتبات: `python -m src.calibration`
   (اختياري) تقرير تغطية ESCO: `python -m src.esco --report` (يتطلب تنزيل الملف حسب `SOURCES.md §3`)
6. (اختياري) جهّز الترجمة العربية للأسئلة واعتمدها (بوابة خطوتين):
   `python -m src.question_i18n` → `python -m src.review --review-translations` → `python -m src.review --approve-translations`
   (بدونها يبقى نص الاختبار إنجليزيًا مع caption صريح في وضع العربية)
7. شغّل التطبيق:
   `python -m streamlit run app.py`
   (اختياري) لتفعيل مزوّد LLM قبل التشغيل — `$env:SCA_LLM_API_KEY="..."` و`$env:SCA_LLM_MODEL="gpt-4o-mini"` (و`SCA_LLM_BASE_URL` لأي بوابة متوافقة مثل DeepSeek/Ollama)؛ بدونها يبقى السرد من قوالب حتمية تمامًا كما قبل P19.
8. الاختبارات (415):
   `python -m unittest discover -s tests -t . -v`

## مراحل المنصة (P1–P20)

| # | المرحلة | الملف الرئيسي |
|---|---|---|
| P1 | إطار الكفاءة + O*NET 31.1 + خريطة 30 مهنة | `docs/research/` |
| P2 | ترحيلات SQLite + جداول `test_*` | `migrations/` |
| P3 | بنك الأسئلة (31 معتمدًا، PY-01..PY-09) | `seeds/`, `src/seed.py` |
| P4 | محرك الجلسات + grading حتمي | `src/assessment.py` |
| P5 | تنفيذ معزول (sandbox) + `coding`/`debug` | `src/sandbox.py` |
| P6 | درجة الكفاءة `rule_v1` + تكيّفي قواعدي | `src/scoring.py` |
| P7 | وكيل مستشار من الأدلة (LLM اختياري → draft) | `src/agent.py` |
| P8 | جسر الكفاءة → التوصية + إثراء O*NET | `src/career.py` |
| P9 | سيرة ذاتية ثنائية اللغة من الأدلة | `src/cv_builder.py` |
| P10 | مهام المهنة + فجوة الأدوات (O*NET) | `src/job_integration.py` |
| P11 | واجهة الاختبار/الملف/الـ CV/ملخص المهنة | `app.py` |
| P12 | صفحة المستشار + تصدير CV → PDF | `app.py`, `src/report_pdf.py` |
| P13 | بوابة مراجعة الأسئلة داخل لوحة المسؤول | `src/review.py`, `app.py` |
| P14 | معايرة عتبات `rule_v1` (شبكة حساسية + تقرير بيانات صادق) | `src/calibration.py`, `src/scoring.py` |
| P15 | تعديل/إضافة/حذف الأسئلة من الواجهة | `src/bank_editor.py`, `app.py` |
| P16 | خصائص تشغيل حتمية + خط أنابيب ملاءمة العتبات (لا يكتب أبدًا) | `src/calibration.py` |
| P17 | مُقيِّما `scenario`/`practical` (rubric + أنماط قبول) | `src/assessment.py`, `src/seed.py`, `src/review.py` |
| P18 | ترجمة الأسئلة العربية (draft → اعتماد خطوتين → خدمة للمعتمد فقط) | `src/question_i18n.py`, `seeds/translations_ar_v1.json` |
| P19 | مزوّد LLM متوافق مع OpenAI (HTTP خام بلا SDK، معطّل بلا مفتاح) | `src/llm_provider.py`, `src/services.py` |
| P20 | مرجع ESCO v1.2.1 (قراءة فقط، مطابقة حرفية، إسناد `CC BY 4.0`) | `src/esco.py`, `data/external/esco/` |

## شكل الـ Dataset المطلوب

أحد الشكلين، والنظام بيتعرف على أسماء الأعمدة تلقائيًا:

- **ملف واحد** فيه عمود للوظيفة (`job_title` / `title` / `position` ...) وعمود للمهارات (`skills` / `job_skills` ...)، والمهارات مفصولة بفاصلة.
- **ملفين** (زي LinkedIn Jobs & Skills على Kaggle): `job_postings.csv` و`job_skills.csv` بيشتركوا في عمود `job_link`.

لو أسماء أعمدتك مختلفة، عدّل القوائم في أول ملف `src/data_processing.py`.

## جرّب بسرعة بدون Dataset (للاختبار فقط)

`python scripts/make_demo_data.py` بيعمل ملف **اصطناعي** `demo_jobs.csv`. النظام بيتجاهله أول ما تحط ملف حقيقي، وبيظهر تحذير في الواجهة طول ما بيستخدمه. **ماتعتمدش على نتايجه.**

## الهيكل

```
app.py               واجهة Streamlit (اختبار + نتائج + مستشار + مسارات + CV)
run_pipeline.py      تنظيف + تحليل + تدريب بأمر واحد
config.py            الإعدادات وحدود تنظيف البيانات وأوزان التوصية
migrations/          ترحيلات SQLite مرقّمة (001..005)
seeds/               بنك الأسئلة (JSON مُراجَع) + الترجمات العربية (P18)
src/data_processing  تنظيف وتوحيد البيانات
src/analysis         التحليل والرسوم (outputs/)
src/train_model      تدريب 4 نماذج ومقارنتها وحفظ الأفضل
src/recommender      التوصية + درجة التوافق + المهارات الناقصة
src/database         SQLite (مع ترحيلات متوافقة مع قواعد البيانات الحالية)
src/migrations       مُشغّل الترحيلات (idempotent)
src/seed             تحميل بنك الأسئلة (لا يعتمد تلقائيًا)
src/review           مراجعة ذاتية الفحص + بوابة الاعتماد (أسئلة + ترجمات)
src/question_i18n    تحميل/فحص/اعتماد ترجمات الأسئلة العربية (P18)
src/llm_provider     مزوّد LLM متوافق مع OpenAI — SCA_LLM_* (P19، اختياري)
src/esco             مرجع ESCO v1.2.1 قراءة فقط — مطابقة حرفية (P20)
src/bank_editor      تعديل/إضافة/حذف الأسئلة من الواجهة (P15)
src/calibration      معايرة وتحقق عتبات rule_v1 + خصائص تشغيل وfit (P14/P16)
src/assessment       محرك الجلسات + graders حتمية
src/sandbox          تنفيذ كود الطلاب في عملية معزولة
src/scoring          محرك الكفاءة rule_v1 + التكيّفي
src/agent            وكيل مستشار من الأدلة (LLM اختياري)
src/career           جسر الكفاءة → التوصية + إثراء O*NET
src/job_integration  مهام المهنة + المهارات الأساسية + فجوة الأدوات
src/cv_builder       سيرة ذاتية من الأدلة (ar/en)
src/services         الـ Backend: التحقق والربط (facade)
src/translations     عربي / English
tests/               الاختبارات (415)
docs/graduation + docs/research   التقرير والسجلات والمصادر
```

## النتيجة التي يحصل عليها الطالب

يعرض التطبيق أفضل 3 مسارات مهنية، درجة توافق، احتمال النموذج الخام، المهارات المطابقة والناقصة، وخطة تعلم بثلاث مراحل. الدرجة = 60% تغطية المهارات الموزونة + 30% ترتيب احتمال النموذج النسبي + 10% ملاءمة الاهتمامات. مثال رمزي: `score = 0.60 × coverage + 0.30 × model_rank + 0.10 × interest_fit`، حيث القيم الثلاث مقيّدة من 0 إلى 1؛ احتمال النموذج الخام يُعرض منفصلًا ولا يُقدَّم على أنه درجة التوافق. عند غياب الاهتمامات، يعاد توزيع الوزن على المكونين الآخرين.

إلى جانب ذلك: **الملف المهاري المُقاس** (مستوى كل فرع فرعي من أدلة الاختبار)، **السيرة الذاتية** المبنية على الأدلة، و**ملخص المهنة** (مهام O*NET + فجوة الأدوات مقارنة بمهاراتك + مرجع ESCO عند المطابقة الحرفية).

## كلمة مرور لوحة المسؤول

لا توجد كلمة مرور افتراضية. أنشئ hash باستخدام `src.security.hash_password`، ثم ضعه في متغير البيئة `ADMIN_PASSWORD_HASH` أو في `.streamlit/secrets.toml` تحت المفتاح `admin_password_hash`. مثال لتوليد hash تفاعليًا:

```powershell
python -c "from getpass import getpass; from src.security import hash_password; print(hash_password(getpass()))"
```

## مصادر البيانات وحدودها

- **O*NET 31.1** (استخدام offline حرفي، الهشات في `docs/research/SOURCES.md`) — الإطار الوظيفي والمهام والأدوات.
- **Kaggle LinkedIn Jobs & Skills** — بيانات الوظائف (الترخيص غير مُتحقَّق منه: بند A2).
- **ESCO v1.2.1** (تحميل يدوي موثّق + هش في `SOURCES.md §1.2/§3`) — مرجع اختياري في ملخص المهنة: يظهر **عند المطابقة الحرفية فقط** مع إسناد `CC BY 4.0`، ولا يكتب في القاعدة إطلاقًا (`src/esco.py`؛ تقرير التغطية: `python -m src.esco --report`).
- حدود "فجوة المهارات": مطابقة بالاسم الحرفي فقط، وأعلام "المطلوب" هي أعلام O*NET نفسها — التفاصيل في `SOURCES.md §5`.

المقاييس المعروضة متوسط وانحراف معياري لتقييم StratifiedGroupKFold على مجموعات بصمات مهارات منفصلة؛ النموذج المحفوظ يعاد تدريبه على كامل البيانات بعد القياس. جهّز dataset الحقيقي قبل استخدام نتائج التوصية، لأن بيانات الديمو اصطناعية.

تصدير PDF يتطلب خطًا عربيًا بصيغة TTF متاحًا في النظام أو داخل `assets/fonts/` باسم `IBMPlexSansArabic-Regular.ttf` أو `NotoNaskhArabic-Regular.ttf`.
