"""Rangement des PDF dans le Cloud et détection des documents déjà présents."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .config import Config, Site, native_path
from .pdfinfo import find_date, pdf_text

INVALID = re.compile(r'[<>:"|?*\x00-\x1f]')


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class Placement:
    path: Path
    recognized: bool  # False : envoyé dans le dossier « A trier »


def _fmt(template: str, d: date) -> str:
    return template.format(date=d.isoformat(), year=f"{d.year:04d}", month=f"{d.month:02d}", day=f"{d.day:02d}")


def _safe(name: str) -> str:
    return INVALID.sub("_", name).strip()


def unique_path(p: Path) -> Path:
    if not p.exists():
        return p
    k = 2
    while True:
        cand = p.with_name(f"{p.stem} {k}{p.suffix}")
        if not cand.exists():
            return cand
        k += 1


def place(cfg: Config, site: Site, data: bytes, fallback_name: str, today: date | None = None) -> Placement:
    """Calcule où ranger le document à partir de son texte (règles du site)."""
    text = pdf_text(data)
    d = find_date(text, site.date_patterns)
    rule = next((r for r in site.rules if re.search(r.match, text or " ")), None)
    if d and rule:
        folder = cfg.cloud_root / native_path(_fmt(rule.dest, d))
        return Placement(unique_path(folder / _safe(_fmt(rule.name, d))), True)
    today = today or date.today()
    stem = _safe(Path(fallback_name).stem) or "document"
    name = f"[{today.isoformat()}] {site.name} - {stem}.pdf"
    return Placement(unique_path(cfg.inbox_dir / name), False)


def base_dirs(cfg: Config, site: Site) -> list[Path]:
    """Dossiers fixes de destination (avant le premier {champ}) pour indexer l'existant."""
    out = []
    for r in site.rules:
        fixed = native_path(r.dest).split("{", 1)[0]
        out.append(cfg.cloud_root / fixed)
    return out


def index_existing(dirs: list[Path]) -> set[str]:
    seen: set[str] = set()
    for d in dirs:
        if not d.is_dir():
            continue
        for f in d.rglob("*.pdf"):
            try:
                seen.add(sha256(f.read_bytes()))
            except OSError:
                pass
    return seen
