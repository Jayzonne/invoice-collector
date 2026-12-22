"""Connexion à myPeopleDoc avec le navigateur Camouwolf et récupération des bulletins de paie.

À lancer avec le Python de Janus, où Camouwolf est installé :
    C:\\Users\\Jayzonne\\Janus\\JanusV2\\runtime\\venv\\Scripts\\python.exe peopledoc_camouwolf.py --login

Modes :
  --login   ouvre une fenêtre, préremplit l'e-mail et le mot de passe (variables IC_USER / IC_PASSWORD),
            tu cliques sur « Log in » et fais le contrôle hCaptcha s'il apparaît, puis tu ouvres la
            liste de tes documents : la session et la page sont mémorisées.
  --run     (par défaut) réutilise la session, télécharge les PDF nouveaux dans --out et affiche un
            résumé JSON sur la dernière ligne. Si la session a expiré : code de sortie 10, ou, avec
            --wait-login MIN, ouvre une fenêtre et attend que tu te connectes.

Le script ne tente jamais de passer le contrôle hCaptcha à ta place : c'est toi qui cliques sur
« Log in ». L'empreinte du navigateur est tirée une seule fois puis réutilisée, pour que
myPeopleDoc reconnaisse le même appareil d'une fois sur l'autre et garde la session.

Dépendances : uniquement camouwolf (et la bibliothèque standard), pour tourner dans le venv de Janus.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urljoin

LOGIN_URL = "https://www.mypeopledoc.com/#/login"
HOME_URL = "https://www.mypeopledoc.com/"
EXIT_LOGIN_REQUIRED = 10

CANDIDATES_JS = r"""
(patterns) => {
  const rx = patterns.map(p => new RegExp(p, 'i'));
  const out = [];
  let i = 0;
  for (const el of document.querySelectorAll('a, button, [role="button"], [role="link"]')) {
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none' || (r.width === 0 && r.height === 0)) continue;
    const href = el.getAttribute('href') || '';
    const label = [el.innerText, el.getAttribute('aria-label'), el.getAttribute('title'),
                   el.getAttribute('download'), href].join(' ');
    const direct = /\.pdf(\?|#|$)/i.test(href) || el.hasAttribute('download');
    if (direct || rx.some(r => r.test(label))) {
      const id = 'pd' + (i++);
      el.setAttribute('data-pd', id);
      out.push({id, href, label: label.trim().slice(0, 120), direct});
    }
  }
  return out;
}
"""
PATTERNS = ["t[ée]l[ée]charger", "download", r"\bpdf\b", "bulletin", "paie", "payslip"]


def home() -> Path:
    base = Path(os.environ.get("INVOICE_COLLECTOR_HOME") or
                Path(os.environ.get("LOCALAPPDATA", Path.home())) / "InvoiceCollector")
    d = base / "camouwolf-peopledoc"
    d.mkdir(parents=True, exist_ok=True)
    return d


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- navigateur
class Browser:
    """Contexte persistant, avec Camouwolf (ou Chrome pour les tests : --engine chrome)."""

    def __init__(self, engine: str, headed: bool):
        self.engine, self.headed = engine, headed
        self._cm = None
        self.ctx = None

    def __enter__(self):
        profile = home() / "profile"
        if self.engine == "camouwolf":
            from camouwolf.sync_api import Camouwolf

            self._cm = Camouwolf(os="windows", persistent_context=True, user_data_dir=str(profile),
                                 headless=not self.headed, locale="fr-FR", humanize=True,
                                 fingerprint=stable_fingerprint())
            self.ctx = self._cm.__enter__()
        else:
            from playwright.sync_api import sync_playwright

            self._cm = sync_playwright()
            pw = self._cm.__enter__()
            self.ctx = pw.chromium.launch_persistent_context(str(profile), channel=self.engine,
                                                             headless=not self.headed, accept_downloads=True)
        self.ctx.set_default_timeout(20000)
        return self

    def __exit__(self, *exc):
        if self.engine != "camouwolf" and self.ctx:
            self.ctx.close()
        if self._cm:
            self._cm.__exit__(*exc)

    def page(self):
        return self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()


def stable_fingerprint() -> dict | None:
    """Tire une empreinte Windows une fois, puis la réutilise (même « appareil » à chaque lancement)."""
    path = home() / "fingerprint.json"
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            pass
    from camouwolf.fingerprints import generate_fingerprint

    fp = generate_fingerprint(os="windows")
    try:
        path.write_text(json.dumps(fp), encoding="utf-8")
    except TypeError:
        log("Empreinte non enregistrable : elle sera tirée à chaque lancement.")
    return fp


def settle(page) -> None:
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    page.wait_for_timeout(1500)  # application monopage : laisse le temps au rendu


def needs_login(page) -> bool:
    if "#/login" in page.url or "/login" in page.url.split("#")[0]:
        return True
    try:
        return page.locator("input[type=password]:visible").count() > 0
    except Exception:
        return False


def prefill(page) -> None:
    """Remplit e-mail et mot de passe si fournis ; ne clique jamais sur « Log in »."""
    user, pwd = os.environ.get("IC_USER"), os.environ.get("IC_PASSWORD")
    try:
        if user:
            page.locator("input[type=email]:visible, input[name*=mail i]:visible, input[type=text]:visible").first.fill(user)
        if pwd:
            page.locator("input[type=password]:visible").first.fill(pwd)
    except Exception as e:
        log(f"Préremplissage impossible : {e}")


def wait_for_login(page, minutes: float) -> bool:
    deadline = time.time() + minutes * 60
    while time.time() < deadline:
        page.wait_for_timeout(2000)
        if not needs_login(page):
            settle(page)
            return True
    return False


def learned_url() -> str:
    p = home() / "documents_url.txt"
    return p.read_text(encoding="utf-8").strip() if p.exists() else HOME_URL


# ---------------------------------------------------------------- documents
def candidates(page) -> list[tuple]:
    found = []
    for frame in page.frames:
        try:
            for c in frame.evaluate(CANDIDATES_JS, PATTERNS):
                found.append((frame, c))
        except Exception:
            continue
    return found


def is_pdf(b: bytes) -> bool:
    return b[:1024].lstrip().startswith(b"%PDF")


def fetch(ctx, page, frame, cand) -> bytes | None:
    href = cand.get("href") or ""
    real_href = href and not href.lower().startswith(("javascript:", "#"))
    if real_href and cand.get("direct"):
        try:
            body = ctx.request.get(urljoin(frame.url, href)).body()
            if is_pdf(body):
                return body
        except Exception:
            pass
    got: list[bytes] = []
    pdf_urls: list[str] = []

    def on_response(r):
        try:
            if "pdf" in (r.headers.get("content-type") or "").lower():
                pdf_urls.append(r.url)
                b = r.body()
                if is_pdf(b):
                    got.append(b)
        except Exception:
            pass

    def on_download(d):
        try:
            got.append(Path(d.path()).read_bytes())
        except Exception:
            pass

    def on_page(p):
        p.on("download", on_download)

    before, list_url = set(ctx.pages), page.url
    ctx.on("response", on_response)
    ctx.on("page", on_page)
    page.on("download", on_download)
    try:
        frame.locator(f"[data-pd='{cand['id']}']").first.click(timeout=10000)
        start = time.time()
        while not got and time.time() - start < 25:
            page.wait_for_timeout(500)
            if set(ctx.pages) - before and time.time() - start > 5:
                break
        if not got:
            urls = pdf_urls + [p.url for p in set(ctx.pages) - before]
            if page.url != list_url:
                urls.append(page.url)
            if real_href:
                urls.append(urljoin(frame.url, href))
            for u in urls:
                if u.startswith("http"):
                    try:
                        b = ctx.request.get(u).body()
                    except Exception:
                        continue
                    if is_pdf(b):
                        got.append(b)
                        break
    except Exception as e:
        log(f"Clic impossible sur « {cand.get('label')} » : {e}")
    finally:
        ctx.remove_listener("response", on_response)
        ctx.remove_listener("page", on_page)
        page.remove_listener("download", on_download)
        for p in set(ctx.pages) - before:
            try:
                p.close()
            except Exception:
                pass
        if page.url != list_url:
            try:
                page.goto(list_url)
                settle(page)
            except Exception:
                pass
    return got[0] if got else None


# ---------------------------------------------------------------- modes
def cmd_login(b: Browser, wait_minutes: float) -> int:
    page = b.page()
    page.goto(learned_url())
    settle(page)
    if needs_login(page):
        if "#/login" not in page.url:
            page.goto(LOGIN_URL)
            settle(page)
        prefill(page)
        log("\n1. Clique sur « Log in » dans la fenêtre (et fais le contrôle s'il apparaît).")
        if not wait_for_login(page, wait_minutes):
            log("Connexion non faite dans le temps imparti.")
            return EXIT_LOGIN_REQUIRED
    log("2. Ouvre la liste de tes documents (bulletins de paie) dans la fenêtre.")
    input("3. Reviens ici et appuie sur Entrée… ")
    page = b.page()
    settle(page)
    (home() / "documents_url.txt").write_text(page.url, encoding="utf-8")
    n = len(candidates(page))
    log(f"Page mémorisée : {page.url}\n{n} lien(s) de téléchargement détecté(s).")
    print(json.dumps({"status": "ok", "url": page.url, "candidates": n}))
    return 0


def cmd_run(b: Browser, out: Path, known: set[str], max_new: int, stop_after: int, wait_minutes: float) -> int:
    page = b.page()
    url = learned_url()
    page.goto(url)
    settle(page)
    if needs_login(page):
        if not (b.headed and wait_minutes > 0):
            print(json.dumps({"status": "login_required"}))
            return EXIT_LOGIN_REQUIRED
        if "#/login" not in page.url:
            page.goto(LOGIN_URL)
            settle(page)
        prefill(page)
        log("Session expirée : clique sur « Log in » dans la fenêtre (et fais le contrôle s'il apparaît).")
        if not wait_for_login(page, wait_minutes):
            print(json.dumps({"status": "login_required"}))
            return EXIT_LOGIN_REQUIRED
        page.goto(url)
        settle(page)
    out.mkdir(parents=True, exist_ok=True)
    files, n_known, streak = [], 0, 0
    cands = candidates(page)
    log(f"{len(cands)} lien(s) candidat(s) sur {page.url}")
    for frame, cand in cands:
        data = fetch(b.ctx, page, frame, cand)
        if not data:
            continue
        h = hashlib.sha256(data).hexdigest()
        if h in known:
            n_known += 1
            streak += 1
            if streak >= stop_after:
                break
            continue
        streak = 0
        known.add(h)
        f = out / f"{h}.pdf"
        f.write_bytes(data)
        files.append({"path": str(f), "sha256": h, "label": cand.get("label", "")})
        if len(files) >= max_new:
            break
    print(json.dumps({"status": "ok", "files": files, "known": n_known}))
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--login", action="store_true")
    p.add_argument("--run", action="store_true")
    p.add_argument("--headed", action="store_true", help="affiche la fenêtre")
    p.add_argument("--wait-login", type=float, default=0, metavar="MIN",
                   help="en --run, attend que tu te connectes (minutes) si la session a expiré")
    p.add_argument("--out", type=Path, default=None, help="dossier où déposer les PDF")
    p.add_argument("--known", type=Path, help="fichier d'empreintes SHA-256 déjà rangées (une par ligne)")
    p.add_argument("--max", type=int, default=12)
    p.add_argument("--stop-after-known", type=int, default=3)
    p.add_argument("--engine", default=os.environ.get("IC_ENGINE", "camouwolf"), help="camouwolf (défaut) ou chrome/msedge pour tester")
    a = p.parse_args(argv)
    known = set()
    if a.known and a.known.exists():
        known = {line.strip() for line in a.known.read_text(encoding="utf-8").splitlines() if line.strip()}
    with Browser(a.engine, headed=a.headed or a.login) as b:
        if a.login:
            return cmd_login(b, a.wait_login or 10)
        return cmd_run(b, a.out or home() / "downloads", known, a.max, a.stop_after_known, a.wait_login)


if __name__ == "__main__":
    sys.exit(main())
