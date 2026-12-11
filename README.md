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
config.py            كل الإعدادات (ومنها كلمة مرور المسؤول)
src/data_processing  تنظيف وتوحيد البيانات
src/analysis         التحليل والرسوم (outputs/)
src/train_model      تدريب 4 نماذج ومقارنتها وحفظ الأفضل
src/recommender      التوصية + درجة التوافق + المهارات الناقصة
src/database         SQLite (7 جداول + عمليات CRUD)
src/services         الـ Backend: التحقق والربط
src/translations     عربي / English
tests/               الاختبارات
```

## درجة التوافق

`60% توافق المهارات (موزون بأهمية المهارة ومستواك) + 30% توافق النموذج + 10% توافق الاهتمامات`
(لو مفيش اهتمامات، الوزنين الأولين بيتعادل توزيعهم).

## كلمة مرور لوحة المسؤول

الافتراضي `admin123` في `config.py`. غيّرها.
"# Smart_Career_Advisor" 
"# Smart_Career_Advisor" 
"# Smart_Career_Advisor" 
"# Smart_Career_Advisor" 
