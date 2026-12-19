import sys
import pandas as pd, numpy as np, sklearn, plotly, joblib, sqlite3, streamlit
print("Python:", sys.version.split()[0])
print("Pandas:", pd.__version__, "| NumPy:", np.__version__, "| Scikit-learn:", sklearn.__version__)
print("Plotly:", plotly.__version__, "| Joblib:", joblib.__version__)
print("SQLite:", sqlite3.sqlite_version, "| Streamlit:", streamlit.__version__)
print("\nAll libraries work successfully")
