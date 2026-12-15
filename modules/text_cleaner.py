"""Normalize text without destroying punctuation used in skill names."""
import re
import unicodedata

def clean_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    text = re.sub(r"\r\n?", "\n", text)
    return re.sub(r"\s+", " ", text).strip()
