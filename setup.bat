@echo off
echo Installing libraries...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
echo.
echo Done. Put your CSV in data\raw then run: python run_pipeline.py
pause
