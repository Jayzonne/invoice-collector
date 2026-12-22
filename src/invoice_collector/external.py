"""Sites pilotés par un navigateur externe (Camouwolf, via le Python de Janus)."""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import credentials, notify
from .collector import SiteResult
from .config import Config, Site, app_dir
from .filing import base_dirs, index_existing, place
from .state import State

log = logging.getLogger(__name__)
SCRIPT = "peopledoc_camouwolf.py"
EXIT_LOGIN_REQUIRED = 10


def script_path() -> Path:
    """Copie le script embarqué dans %LOCALAPPDATA%\\InvoiceCollector\\scripts (chemin stable)."""
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    src = root / "scripts" / SCRIPT
    dst = app_dir() / "scripts" / SCRIPT
    dst.parent.mkdir(exist_ok=True)
    if src.exists() and (not dst.exists() or src.read_bytes() != dst.read_bytes()):
        shutil.copy2(src, dst)
    return dst


def _python(site: Site) -> str:
    py = site.camouwolf_python
    if not py or not Path(py).exists():
        raise FileNotFoundError(f"Python de Camouwolf introuvable : {py!r} (réglage camouwolf_python dans config.yaml)")
    return py


def _env(site: Site) -> dict:
    env = dict(os.environ, INVOICE_COLLECTOR_HOME=str(app_dir()), PYTHONIOENCODING="utf-8")
    creds = credentials.get(site.key)
    if creds:  # transmis au seul processus enfant, jamais écrits sur disque
        env["IC_USER"], env["IC_PASSWORD"] = creds
    return env


def _last_json(stdout: str) -> dict:
    for line in reversed(stdout.strip().splitlines()):
        try:
            return json.loads(line)
        except ValueError:
            continue
    return {}


def login(cfg: Config, site: Site) -> int:
    """Mode interactif (--setup) : la console reste attachée pour la touche Entrée."""
    cmd = [_python(site), str(script_path()), "--login", "--wait-login", str(cfg.login_wait_minutes)]
    return subprocess.run(cmd, env=_env(site)).returncode


def _run_once(cfg: Config, site: Site, out: Path, known_file: Path, headed: bool) -> tuple[int, dict]:
    cmd = [_python(site), str(script_path()), "--run", "--out", str(out), "--known", str(known_file),
           "--max", str(cfg.max_new_per_site), "--stop-after-known", str(cfg.stop_after_known)]
    if headed:
        cmd += ["--headed", "--wait-login", str(cfg.login_wait_minutes)]
    p = subprocess.run(cmd, env=_env(site), capture_output=True, text=True, encoding="utf-8",
                       timeout=(cfg.login_wait_minutes + 15) * 60)
    for line in p.stderr.strip().splitlines():
        log.info("%s : %s", site.name, line)
    return p.returncode, _last_json(p.stdout)


def collect(cfg: Config, state: State, site: Site) -> SiteResult:
    res = SiteResult(site.key)
    existing = index_existing(base_dirs(cfg, site)) | set(state.data["hashes"])
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        known_file = tmp / "known.txt"
        known_file.write_text("\n".join(sorted(existing)), encoding="utf-8")
        code, out = _run_once(cfg, site, tmp / "pdf", known_file, headed=False)
        if code == EXIT_LOGIN_REQUIRED:
            notify.message("Invoice Collector",
                           f"Connecte-toi à {site.name} dans la fenêtre qui s'ouvre : clique sur « Log in » "
                           "(identifiants préremplis s'ils sont enregistrés). La récupération reprendra toute seule.")
            code, out = _run_once(cfg, site, tmp / "pdf", known_file, headed=True)
        if code != 0 or out.get("status") != "ok":
            res.error = "connexion non effectuée" if code == EXIT_LOGIN_REQUIRED else f"échec (code {code})"
            return res
        res.known = out.get("known", 0)
        for f in out.get("files", []):
            data = Path(f["path"]).read_bytes()
            pl = place(cfg, site, data, f.get("label") or "bulletin")
            pl.path.parent.mkdir(parents=True, exist_ok=True)
            pl.path.write_bytes(data)
            state.remember(f["sha256"], str(pl.path))
            (res.new if pl.recognized else res.unsorted).append(pl.path)
            log.info("%s : rangé %s", site.name, pl.path)
    state.save()
    return res
