# Implementation notes

- `app.py`: dark horizontal navigation, light rounded workspace and gray orbit backdrop, pastel career cards, compact score ring, career search/sort/coverage filters, and a profile/learning-plan panel to match the supplied reference; retains the grouped areas, assessment wizard, explanations, PDF, progress, privacy and admin controls.
- `src/recommender.py`, `src/train_model.py`, `src/services.py`: raw model probability separated from relative ranking; continuous TF-IDF interest relevance; unsupported interest categories hidden; relaxed RFC-style email validation; grouped cross-validation with mean and standard deviation; robust overview metrics; learned skills contribute to a refreshed assessment.
- `src/database.py`: additive `learning_progress` table and CRUD methods; existing database tables are preserved.
- `src/analysis.py`, `src/translations.py`, `src/report_pdf.py`: translated chart titles, bilingual UI labels, and an Arabic-capable PDF report.
- `assets/style.css`, `.streamlit/config.toml`: coordinated light/dark palettes, readable pastel job cards, responsive spacing, and mobile touch/layout improvements.
- `tests/test_all.py`: email validation, learning progress and translation coverage checks.
- Repository hygiene: pinned dependencies, corrected `.gitignore`, `scripts/check_env.py`, GitHub Actions workflow, MIT license and updated README.

## Manual setup

- Add a real CSV dataset under `data/raw/`, then run `python run_pipeline.py` after installing `requirements.txt`.
- Set `ADMIN_PASSWORD_HASH` to the output of `src.security.hash_password`, or add `admin_password_hash` to `.streamlit/secrets.toml`.
- For PDF export on systems without Arial/DejaVu, add an Arabic-capable TTF font to `assets/fonts/` using one of the names documented in README.

## Verification

- Python source compilation succeeded with the bundled Python 3.12 interpreter.
- The unit test command was attempted, but this environment does not contain the project dependencies (`joblib` was the first missing package); install `requirements.txt` and rerun `python -m unittest discover -s tests -t . -v`.
- The app was not rendered in a live browser. The local ignored model predates grouped evaluation; rerun the pipeline with the real dataset before presenting the new evaluation metrics.
- The screen flow is grouped into the four student areas plus Admin, but the implementation still lives in `app.py`; the report's physical `pages/*.py` and `st.navigation` split is not complete.
- IBM Plex Sans Arabic WOFF2 is not bundled. CSS uses IBM Plex/Cairo/system fallbacks; add the licensed font asset before claiming identical Arabic typography on every device.
