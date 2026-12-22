"""Chargement de la configuration et emplacements des fichiers de l'application."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

APP_NAME = "InvoiceCollector"


def app_dir() -> Path:
    """Dossier de travail : %LOCALAPPDATA%\\InvoiceCollector (ou ~/.invoice-collector hors Windows)."""
    override = os.environ.get("INVOICE_COLLECTOR_HOME")
    if override:
        base = Path(override)
    elif os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / APP_NAME
    else:
        base = Path.home() / ".invoice-collector"
    base.mkdir(parents=True, exist_ok=True)
    return base


def bundled_example_config() -> Path:
    """config.example.yaml, à côté du code ou embarqué dans l'exécutable PyInstaller."""
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    return root / "config.example.yaml"


def native_path(p: str) -> str:
    """Accepte des chemins écrits avec \\ ou / et les convertit pour l'OS courant."""
    return p.replace("\\", os.sep).replace("/", os.sep)


@dataclass
class Rule:
    match: str
    dest: str
    name: str


@dataclass
class Site:
    key: str
    name: str
    start_url: str
    enabled: bool = True
    login_markers: list[str] = field(default_factory=list)
    link_patterns: list[str] = field(default_factory=lambda: ["t[ée]l[ée]charger", "pdf"])
    date_patterns: list[str] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)
    download_selector: str | None = None
    engine: str = "default"  # "camouwolf" : navigateur externe via le Python de Janus
    camouwolf_python: str | None = None


@dataclass
class Config:
    cloud_root: Path
    inbox: str = "00 - A trier"
    min_interval_hours: float = 20
    browser_channel: str = "msedge"
    max_new_per_site: int = 12
    stop_after_known: int = 3
    login_wait_minutes: float = 10
    sites: dict[str, Site] = field(default_factory=dict)
    path: Path | None = None

    @property
    def inbox_dir(self) -> Path:
        return self.cloud_root / native_path(self.inbox)


def config_path() -> Path:
    return app_dir() / "config.yaml"


def ensure_config() -> Path:
    """Crée config.yaml à partir de l'exemple s'il n'existe pas encore."""
    p = config_path()
    if not p.exists():
        p.write_text(bundled_example_config().read_text(encoding="utf-8"), encoding="utf-8")
    return p


def load_config(path: Path | None = None) -> Config:
    path = path or ensure_config()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    sites = {}
    for key, s in (raw.get("sites") or {}).items():
        rules = [Rule(**r) for r in s.get("rules", [])]
        sites[key] = Site(
            key=key,
            name=s.get("name", key),
            start_url=s.get("start_url", "about:blank"),
            enabled=s.get("enabled", True),
            login_markers=s.get("login_markers", []),
            link_patterns=s.get("link_patterns", ["t[ée]l[ée]charger", "pdf"]),
            date_patterns=s.get("date_patterns", []),
            rules=rules,
            download_selector=s.get("download_selector"),
            engine=s.get("engine", "default"),
            camouwolf_python=s.get("camouwolf_python"),
        )
    return Config(
        cloud_root=Path(native_path(str(raw["cloud_root"]))),
        inbox=raw.get("inbox", "00 - A trier"),
        min_interval_hours=float(raw.get("min_interval_hours", 20)),
        browser_channel=raw.get("browser_channel", "msedge"),
        max_new_per_site=int(raw.get("max_new_per_site", 12)),
        stop_after_known=int(raw.get("stop_after_known", 3)),
        login_wait_minutes=float(raw.get("login_wait_minutes", 10)),
        sites=sites,
        path=path,
    )
