"""Installation : copie de l'exécutable, raccourci de démarrage et raccourci du menu Démarrer."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from .config import app_dir, ensure_config

EXE_NAME = "invoice-collector.exe"


def installed_exe() -> Path:
    return app_dir() / EXE_NAME


def _programs_dir() -> Path:
    return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def startup_shortcut() -> Path:
    return _programs_dir() / "Startup" / "Invoice Collector.lnk"


def menu_shortcut() -> Path:
    return _programs_dir() / "Invoice Collector.lnk"


def _make_shortcut(lnk: Path, target: Path, args: str, minimized: bool) -> None:
    esc = lambda s: str(s).replace("'", "''")  # noqa: E731
    ps = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut('" + esc(lnk) + "');"
        "$s.TargetPath = '" + esc(target) + "';"
        "$s.Arguments = '" + esc(args) + "';"
        "$s.WorkingDirectory = '" + esc(target.parent) + "';"
        f"$s.WindowStyle = {7 if minimized else 1};"
        "$s.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True, capture_output=True)


def is_installed() -> bool:
    return os.name == "nt" and installed_exe().exists() and startup_shortcut().exists()


def install() -> Path:
    if os.name != "nt":
        raise SystemExit("L'installation n'est possible que sous Windows.")
    ensure_config()
    target = installed_exe()
    if getattr(sys, "frozen", False):
        src = Path(sys.executable).resolve()
        if src != target.resolve():
            shutil.copy2(src, target)
    else:
        raise SystemExit("Installe depuis l'exécutable invoice-collector.exe (ou lance --run directement en Python).")
    _make_shortcut(startup_shortcut(), target, "--run --at-startup", minimized=True)
    _make_shortcut(menu_shortcut(), target, "", minimized=False)
    return target


def uninstall() -> None:
    for lnk in (startup_shortcut(), menu_shortcut()):
        try:
            lnk.unlink()
        except FileNotFoundError:
            pass
    print("Raccourcis supprimés : la collecte ne se lancera plus au démarrage.")
    print(f"Tes réglages et la session du navigateur restent dans {app_dir()} (supprimable à la main).")
