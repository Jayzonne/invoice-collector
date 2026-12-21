"""Mémoire de l'application : documents déjà récupérés, pages apprises, dernière exécution."""
from __future__ import annotations

import json
import time
from pathlib import Path

from .config import app_dir


class State:
    def __init__(self, path: Path | None = None):
        self.path = path or app_dir() / "state.json"
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}
        self.data.setdefault("hashes", {})      # sha256 -> chemin rangé
        self.data.setdefault("learned_urls", {})  # site -> page des factures
        self.data.setdefault("last_run", 0)

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def known(self, h: str) -> bool:
        return h in self.data["hashes"]

    def remember(self, h: str, where: str) -> None:
        self.data["hashes"][h] = where

    def learned_url(self, site: str) -> str | None:
        return self.data["learned_urls"].get(site)

    def learn_url(self, site: str, url: str) -> None:
        self.data["learned_urls"][site] = url

    def due(self, min_hours: float) -> bool:
        return time.time() - self.data["last_run"] >= min_hours * 3600

    def mark_run(self) -> None:
        self.data["last_run"] = time.time()
