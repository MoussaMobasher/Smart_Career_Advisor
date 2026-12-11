"""Creates a SMALL DEMO file so you can test the whole system quickly.

!!! THIS DATA IS ARTIFICIAL. It is for testing the code only. !!!
The file is named demo_jobs.csv; the system ignores it as soon as a real
CSV exists in data/raw/ and shows a warning while it is being used.
"""
import random
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import DATA_RAW  # noqa: E402

PROFILES = {
    "Data Analyst": (["sql", "excel", "power bi", "tableau", "statistics", "python", "data visualization"],
                     ["pandas", "r", "reporting", "etl", "google analytics"]),
    "Data Scientist": (["python", "machine learning", "statistics", "sql", "pandas", "scikit-learn"],
                       ["deep learning", "tensorflow", "nlp", "data visualization", "r", "spark"]),
    "Machine Learning Engineer": (["python", "machine learning", "tensorflow", "deep learning", "docker"],
                                  ["pytorch", "mlops", "aws", "kubernetes", "scikit-learn", "sql"]),
    "Data Engineer": (["sql", "python", "etl", "spark", "airflow", "data warehousing"],
                      ["aws", "kafka", "docker", "hadoop", "postgresql", "azure"]),
    "Backend Developer": (["python", "sql", "rest api", "git", "postgresql"],
                          ["django", "flask", "docker", "node.js", "java", "redis", "aws"]),
    "Frontend Developer": (["javascript", "html", "css", "react", "git"],
                           ["typescript", "vue", "angular", "tailwind", "rest api", "figma"]),
    "Full Stack Developer": (["javascript", "html", "css", "react", "node.js", "sql", "git"],
                             ["typescript", "mongodb", "docker", "rest api", "postgresql"]),
    "Mobile Developer": (["java", "kotlin", "android", "git", "rest api"],
                         ["swift", "flutter", "react native", "firebase", "dart"]),
    "Devops Engineer": (["linux", "docker", "kubernetes", "ci/cd", "git", "aws"],
                        ["terraform", "ansible", "jenkins", "python", "bash", "azure", "monitoring"]),
    "Cybersecurity Analyst": (["network security", "linux", "siem", "incident response", "risk assessment"],
                              ["penetration testing", "firewalls", "python", "cryptography", "wireshark"]),
    "Ui Ux Designer": (["figma", "user research", "wireframing", "prototyping", "adobe xd"],
                       ["html", "css", "usability testing", "photoshop", "design systems"]),
    "Qa Engineer": (["manual testing", "test automation", "selenium", "jira", "sql"],
                    ["python", "java", "api testing", "postman", "ci/cd", "git"]),
}
GENERAL = ["communication", "teamwork", "problem solving", "agile"]
PREFIX = ["", "", "", "Senior ", "Junior "]

random.seed(7)
rows = []
for title, (core, optional) in PROFILES.items():
    for _ in range(250):
        sk = [s for s in core if random.random() < 0.85]
        sk += [s for s in optional if random.random() < 0.35]
        sk += [s for s in GENERAL if random.random() < 0.25]
        if sk:
            random.shuffle(sk)
            rows.append({"job_title": random.choice(PREFIX) + title,
                         "skills": ", ".join(sk)})

path = DATA_RAW / "demo_jobs.csv"
pd.DataFrame(rows).to_csv(path, index=False)
print(f"DEMO file written: {path} ({len(rows)} rows). ARTIFICIAL - for testing only.")
