"""Explicit skill concepts with boundary-aware aliases."""
from pathlib import Path
import csv
import re
from .text_cleaner import clean_text

DATA = Path(__file__).resolve().parents[1] / "data" / "skills.csv"

def load_skills():
    with DATA.open(encoding="utf-8", newline="") as f:
        return {row["skill"]: tuple(dict.fromkeys([row["skill"], *row["aliases"].split("|")])) for row in csv.DictReader(f)}

def extract_skills(text, catalog=None):
    catalog = load_skills() if catalog is None else catalog
    text = clean_text(text)
    found = []
    for skill, aliases in catalog.items():
        for alias in aliases:
            pattern = r"(?<![\w.+#])" + re.escape(alias).replace(r"\ ", r"\s+") + r"(?![\w+#])"
            if re.search(pattern, text, re.I):
                found.append(skill)
                break
    return sorted(found, key=str.casefold)
