# Smart Career Advisor

نظام توصية وظيفية: بيرشّح أفضل 3 وظائف حسب مهارات الطالب واهتماماته وتخصصه، ويحدد المهارات الناقصة وخطة التطوير.

## التشغيل على Windows (VS Code)

1. افتح المجلد في VS Code، وافتح Terminal.
2. ثبّت المكتبات (مرة واحدة):
   `python -m pip install -r requirements.txt`
3. **حط ملف الـ Dataset الحقيقي (CSV) في `data\raw\`** (التفاصيل تحت).
4. جهّز البيانات وفعّل التدريب:
   `python run_pipeline.py`
5. شغّل التطبيق:
   `python -m streamlit run app.py`
6. الاختبارات:
   `python -m unittest discover -s tests -t . -v`

## شكل الـ Dataset المطلوب

أحد الشكلين، والنظام بيتعرف على أسماء الأعمدة تلقائيًا:

- **ملف واحد** فيه عمود للوظيفة (`job_title` / `title` / `position` ...) وعمود للمهارات (`skills` / `job_skills` ...)، والمهارات مفصولة بفاصلة.
- **ملفين** (زي LinkedIn Jobs & Skills على Kaggle): `job_postings.csv` و`job_skills.csv` بيشتركوا في عمود `job_link`.

لو أسماء أعمدتك مختلفة، عدّل القوائم في أول ملف `src/data_processing.py`.

## جرّب بسرعة بدون Dataset (للاختبار فقط)

`python scripts/make_demo_data.py` بيعمل ملف **اصطناعي** `demo_jobs.csv`. النظام بيتجاهله أول ما تحط ملف حقيقي، وبيظهر تحذير في الواجهة طول ما بيستخدمه. **ماتعتمدش على نتايجه.**

## الهيكل

```
app.py               واجهة Streamlit
run_pipeline.py      تنظيف + تحليل + تدريب بأمر واحد
config.py            الإعدادات وحدود تنظيف البيانات وأوزان التوصية
src/data_processing  تنظيف وتوحيد البيانات
src/analysis         التحليل والرسوم (outputs/)
src/train_model      تدريب 4 نماذج ومقارنتها وحفظ الأفضل
src/recommender      التوصية + درجة التوافق + المهارات الناقصة
src/database         SQLite (مع ترحيلات متوافقة مع قواعد البيانات الحالية)
src/services         الـ Backend: التحقق والربط
src/translations     عربي / English
tests/               الاختبارات
```

## النتيجة التي يحصل عليها الطالب

يعرض التطبيق أفضل 3 مسارات مهنية، درجة توافق، احتمال النموذج الخام، المهارات المطابقة والناقصة، وخطة تعلم بثلاث مراحل. الدرجة = 60% تغطية المهارات الموزونة + 30% ترتيب احتمال النموذج النسبي + 10% ملاءمة الاهتمامات. مثال رمزي: `score = 0.60 × coverage + 0.30 × model_rank + 0.10 × interest_fit`، حيث القيم الثلاث مقيّمة من 0 إلى 1؛ احتمال النموذج الخام يُعرض منفصلًا ولا يُقدّم على أنه درجة التوافق. عند غياب الاهتمامات، يعاد توزيع الوزن على المكونين الآخرين.

## كلمة مرور لوحة المسؤول

لا توجد كلمة مرور افتراضية. أنشئ hash باستخدام `src.security.hash_password`، ثم ضعه في متغير البيئة `ADMIN_PASSWORD_HASH` أو في `.streamlit/secrets.toml` تحت المفتاح `admin_password_hash`. مثال لتوليد hash تفاعليًا:

```powershell
python -c "from getpass import getpass; from src.security import hash_password; print(hash_password(getpass()))"
```

المقاييس المعروضة متوسط وانحراف معياري لتقييم StratifiedGroupKFold على مجموعات بصمات مهارات منفصلة؛ النموذج المحفوظ يعاد تدريبه على كامل البيانات بعد القياس. جهّز dataset الحقيقي قبل استخدام نتائج التوصية، لأن بيانات الديمو اصطناعية.

تصدير PDF يتطلب خطًا عربيًا بصيغة TTF متاحًا في النظام أو داخل `assets/fonts/` باسم `IBMPlexSansArabic-Regular.ttf` أو `NotoNaskhArabic-Regular.ttf`.
