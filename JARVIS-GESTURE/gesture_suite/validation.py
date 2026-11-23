"""validation.py - input rules shared by the admin screens."""

import re

VALID_COURSES = [
    "B.Tech CSE", "B.Tech ECE", "B.Tech ME", "B.Tech CE", "B.Tech AI/ML",
    "B.Tech Data Science", "BCA", "MCA", "MBA", "BBA", "BSc IT", "MSc IT",
    "Diploma CSE", "Diploma ECE",
]

_EMAIL_RE = re.compile(r"^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$")


def is_valid_email(email: str) -> bool:
    return bool(_EMAIL_RE.match((email or "").strip()))


def clean_name(name: str) -> str:
    """Trim and collapse whitespace; strip control characters."""
    name = re.sub(r"[\x00-\x1f\x7f]", "", name or "")
    return re.sub(r"\s+", " ", name).strip()
