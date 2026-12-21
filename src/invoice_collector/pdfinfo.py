"""Lecture du texte d'un PDF et extraction de sa date."""
from __future__ import annotations

import io
import re
from datetime import date

from pypdf import PdfReader

MOIS = {
    "janvier": 1, "fevrier": 2, "février": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
    "juillet": 7, "aout": 8, "août": 8, "septembre": 9, "octobre": 10, "novembre": 11,
    "decembre": 12, "décembre": 12,
}
NUMERIC = re.compile(r"(\d{1,2})[/ .-](\d{1,2})[/ .-](\d{4})")
LITERAL = re.compile(r"(\d{1,2})(?:er)?\s+(" + "|".join(MOIS) + r")\s+(\d{4})", re.I)


def is_pdf(data: bytes) -> bool:
    return data[:1024].lstrip().startswith(b"%PDF")


def pdf_text(data: bytes, max_pages: int = 3) -> str:
    try:
        reader = PdfReader(io.BytesIO(data))
        return "\n".join((p.extract_text() or "") for p in reader.pages[:max_pages])
    except Exception:
        return ""


def parse_date(s: str) -> date | None:
    m = NUMERIC.search(s)
    if m:
        d, mo, y = map(int, m.groups())
    else:
        m = LITERAL.search(s)
        if not m:
            return None
        d, mo, y = int(m[1]), MOIS[m[2].lower()], int(m[3])
    try:
        out = date(y, mo, d)
    except ValueError:
        return None
    return out if 2000 <= out.year <= 2100 else None


def find_date(text: str, patterns: list[str]) -> date | None:
    """Essaie d'abord les motifs propres au site, puis la première date plausible du document."""
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            got = parse_date(m.group(1) if m.groups() else m.group(0))
            if got:
                return got
    for rx in (NUMERIC, LITERAL):
        m = rx.search(text)
        if m:
            got = parse_date(m.group(0))
            if got:
                return got
    return None
