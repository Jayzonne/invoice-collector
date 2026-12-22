"""Pilotage du navigateur : connexion, détection des liens de factures, téléchargement et rangement."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin

from playwright.sync_api import BrowserContext, Frame, Page, sync_playwright
from playwright.sync_api import Error as PWError
from playwright.sync_api import TimeoutError as PWTimeout

from . import credentials, notify
from .config import Config, Site, app_dir
from .filing import base_dirs, index_existing, place, sha256
from .pdfinfo import is_pdf
from .state import State

log = logging.getLogger(__name__)

CANDIDATES_JS = r"""
(patterns) => {
  const rx = patterns.map(p => new RegExp(p, 'i'));
  const out = [];
  const els = document.querySelectorAll('a, button, [role="button"], [role="link"]');
  let i = 0;
  for (const el of els) {
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none' || (r.width === 0 && r.height === 0)) continue;
    const href = el.getAttribute('href') || '';
    const label = [el.innerText, el.getAttribute('aria-label'), el.getAttribute('title'),
                   el.getAttribute('download'), href].join(' ');
    const isPdfHref = /\.pdf(\?|#|$)/i.test(href) || el.hasAttribute('download');
    if (isPdfHref || rx.some(r => r.test(label))) {
      const id = 'ic' + (i++);
      el.setAttribute('data-ic', id);
      out.push({id, href, label: label.trim().slice(0, 120), direct: isPdfHref});
    }
  }
  return out;
}
"""


class LoginRequired(Exception):
    pass


@dataclass
class SiteResult:
    site: str
    new: list[Path] = field(default_factory=list)
    unsorted: list[Path] = field(default_factory=list)
    known: int = 0
    error: str | None = None


class Collector:
    def __init__(self, cfg: Config, state: State, headed: bool = False, profile_dir: Path | None = None):
        self.cfg, self.state, self.headed = cfg, state, headed
        self.profile_dir = profile_dir or app_dir() / "profile"
        self._pw = None
        self.ctx: BrowserContext | None = None

    # ---------- navigateur ----------
    def __enter__(self):
        self._pw = sync_playwright().start()
        self._open(self.headed)
        return self

    def __exit__(self, *exc):
        if self.ctx:
            self.ctx.close()
        if self._pw:
            self._pw.stop()

    def _open(self, headed: bool) -> None:
        if self.ctx:
            self.ctx.close()
        self.headed = headed
        kwargs = dict(user_data_dir=str(self.profile_dir), headless=not headed, accept_downloads=True,
                      locale="fr-FR", viewport={"width": 1366, "height": 900})
        if self.cfg.browser_channel:
            kwargs["channel"] = self.cfg.browser_channel
        self.ctx = self._pw.chromium.launch_persistent_context(**kwargs)
        self.ctx.set_default_timeout(20000)

    def page(self) -> Page:
        pages = self.ctx.pages
        return pages[0] if pages else self.ctx.new_page()

    @staticmethod
    def _settle(page: Page) -> None:
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except PWTimeout:
            pass

    # ---------- connexion ----------
    def needs_login(self, page: Page, site: Site) -> bool:
        url = page.url.lower()
        if any(m.lower() in url for m in site.login_markers):
            return True
        try:
            return page.locator("input[type=password]:visible").count() > 0
        except PWError:
            return False

    def try_autologin(self, page: Page, site: Site) -> None:
        creds = credentials.get(site.key)
        if not creds:
            return
        user, pwd = creds
        user_sel = ("input[type=email]:visible, input[autocomplete=username]:visible, input[name*=login i]:visible, "
                    "input[name*=user i]:visible, input[name*=mail i]:visible, input[id*=login i]:visible, "
                    "input[type=text]:visible, input[type=tel]:visible")
        for _ in range(3):  # gère les connexions en 2 étapes (identifiant puis mot de passe)
            pw = page.locator("input[type=password]:visible")
            us = page.locator(user_sel)
            if pw.count():
                if us.count() and not us.first.input_value():
                    us.first.fill(user)
                pw.first.fill(pwd)
                pw.first.press("Enter")
                self._settle(page)
                return
            if us.count():
                us.first.fill(user)
                us.first.press("Enter")
                self._settle(page)
                time.sleep(2)
            else:
                return

    def ensure_logged_in(self, page: Page, site: Site, url: str) -> None:
        if not self.needs_login(page, site):
            return
        log.info("%s : connexion nécessaire", site.name)
        self.try_autologin(page, site)
        page.goto(url, wait_until="domcontentloaded")
        self._settle(page)
        if not self.needs_login(page, site):
            return
        if not self.headed:
            raise LoginRequired(site.key)
        notify.message("Invoice Collector",
                       f"Connecte-toi à {site.name} dans la fenêtre du navigateur "
                       f"(coche « rester connecté » si proposé). La récupération reprendra toute seule.")
        deadline = time.time() + self.cfg.login_wait_minutes * 60
        while time.time() < deadline:
            time.sleep(3)
            try:
                if not self.needs_login(page, site):
                    self._settle(page)
                    page.goto(url, wait_until="domcontentloaded")
                    self._settle(page)
                    if not self.needs_login(page, site):
                        return
            except PWError:
                page = self.page()
        raise LoginRequired(site.key)

    # ---------- détection et téléchargement ----------
    def candidates(self, page: Page, site: Site) -> list[tuple[Frame, dict]]:
        found = []
        for frame in page.frames:
            try:
                if site.download_selector:
                    loc = frame.locator(site.download_selector)
                    for i in range(loc.count()):
                        loc.nth(i).evaluate("(el, id) => el.setAttribute('data-ic', id)", f"sel{i}")
                        href = loc.nth(i).get_attribute("href") or ""
                        found.append((frame, {"id": f"sel{i}", "href": href, "label": "", "direct": href.lower().endswith(".pdf")}))
                else:
                    for c in frame.evaluate(CANDIDATES_JS, site.link_patterns):
                        found.append((frame, c))
            except PWError:
                continue
        return found

    def fetch(self, page: Page, frame: Frame, cand: dict) -> bytes | None:
        href = cand.get("href") or ""
        if href and not href.lower().startswith(("javascript:", "#")) and cand.get("direct"):
            try:
                r = self.ctx.request.get(urljoin(frame.url, href))
                body = r.body()
                if is_pdf(body):
                    return body
            except PWError:
                pass
        captured: list[bytes] = []
        pdf_urls: list[str] = []

        def on_response(resp):
            try:
                if "pdf" in (resp.headers.get("content-type") or "").lower():
                    pdf_urls.append(resp.url)
                    b = resp.body()
                    if is_pdf(b):
                        captured.append(b)
            except PWError:
                pass

        def on_download(d):
            try:
                captured.append(Path(d.path()).read_bytes())
            except (PWError, OSError):
                pass

        def on_page(p):
            p.on("download", on_download)

        before = set(self.ctx.pages)
        list_url = page.url
        self.ctx.on("response", on_response)
        self.ctx.on("page", on_page)
        page.on("download", on_download)
        try:
            frame.locator(f"[data-ic='{cand['id']}']").first.click(timeout=10000)
            start = time.time()
            while not captured and time.time() - start < 25:
                page.wait_for_timeout(500)
                if set(self.ctx.pages) - before and time.time() - start > 5:
                    break  # un onglet s'est ouvert sans livrer de PDF exploitable : on passe au secours
            if not captured:
                # Secours : certains navigateurs (Edge sans fenêtre) n'exposent pas le PDF d'un nouvel onglet.
                urls = pdf_urls + [p.url for p in set(self.ctx.pages) - before]
                if page.url != list_url:
                    urls.append(page.url)
                if href and not href.lower().startswith(("javascript:", "#")):
                    urls.append(urljoin(frame.url, href))
                for u in urls:
                    if not u.startswith("http"):
                        continue
                    try:
                        body = self.ctx.request.get(u).body()
                    except PWError:
                        continue
                    if is_pdf(body):
                        captured.append(body)
                        break
        except PWError as e:
            log.debug("clic impossible sur %s : %s", cand.get("label"), e)
        finally:
            self.ctx.remove_listener("response", on_response)
            self.ctx.remove_listener("page", on_page)
            page.remove_listener("download", on_download)
            for p in set(self.ctx.pages) - before:
                try:
                    p.close()
                except PWError:
                    pass
            if page.url != list_url:
                try:
                    page.goto(list_url, wait_until="domcontentloaded")
                    self._settle(page)
                except PWError:
                    pass
        return captured[0] if captured else None

    # ---------- un site ----------
    def run_site(self, site: Site, full: bool = False) -> SiteResult:
        res = SiteResult(site.key)
        url = self.state.learned_url(site.key) or site.start_url
        page = self.page()
        page.goto(url, wait_until="domcontentloaded")
        self._settle(page)
        self.ensure_logged_in(page, site, url)
        existing = index_existing(base_dirs(self.cfg, site))
        cands = self.candidates(page, site)
        log.info("%s : %d liens candidats sur %s", site.name, len(cands), page.url)
        streak = 0
        for frame, cand in cands:
            data = self.fetch(page, frame, cand)
            if not data:
                continue
            h = sha256(data)
            if self.state.known(h) or h in existing:
                res.known += 1
                streak += 1
                self.state.remember(h, self.state.data["hashes"].get(h, "déjà présent dans le Cloud"))
                if not full and streak >= self.cfg.stop_after_known:
                    break
                continue
            streak = 0
            pl = place(self.cfg, site, data, Path(cand.get("href") or cand.get("label") or "document").name)
            pl.path.parent.mkdir(parents=True, exist_ok=True)
            pl.path.write_bytes(data)
            self.state.remember(h, str(pl.path))
            existing.add(h)
            (res.new if pl.recognized else res.unsorted).append(pl.path)
            log.info("%s : rangé %s", site.name, pl.path)
            if not full and len(res.new) + len(res.unsorted) >= self.cfg.max_new_per_site:
                break
        return res

    def run(self, sites: list[Site], full: bool = False) -> list[SiteResult]:
        results = []
        for site in sites:
            try:
                results.append(self.run_site(site, full))
            except LoginRequired:
                if self.headed:
                    results.append(SiteResult(site.key, error="connexion non effectuée"))
                    continue
                log.info("%s : ouverture d'une fenêtre visible pour la connexion", site.name)
                self._open(headed=True)
                try:
                    results.append(self.run_site(site, full))
                except LoginRequired:
                    results.append(SiteResult(site.key, error="connexion non effectuée"))
                except Exception as e:
                    log.exception("%s : erreur", site.name)
                    results.append(SiteResult(site.key, error=str(e)))
                finally:
                    self._open(headed=False)
            except Exception as e:
                log.exception("%s : erreur", site.name)
                results.append(SiteResult(site.key, error=str(e)))
            self.state.save()
        return results

    # ---------- apprentissage (--setup) ----------
    def learn(self, site: Site) -> None:
        page = self.page()
        url = self.state.learned_url(site.key) or site.start_url
        page.goto(url, wait_until="domcontentloaded")
        print(f"\n=== {site.name} ===")
        print("1. Connecte-toi dans la fenêtre du navigateur (coche « rester connecté » si proposé).")
        print("2. Va sur la page qui affiche la liste de tes factures / documents.")
        input("3. Reviens ici et appuie sur Entrée… ")
        page = self.page()
        self._settle(page)
        self.state.learn_url(site.key, page.url)
        self.state.save()
        n = len(self.candidates(page, site))
        print(f"   Page mémorisée : {page.url}")
        print(f"   {n} lien(s) de téléchargement détecté(s) sur cette page.")
        if n == 0:
            print("   ⚠ Aucun lien trouvé : indique un « download_selector » pour ce site dans config.yaml.")


def summarize(results: list[SiteResult]) -> str:
    lines = []
    for r in results:
        if r.error:
            lines.append(f"{r.site} : {r.error}")
        else:
            lines.append(f"{r.site} : {len(r.new)} nouveau(x), {len(r.unsorted)} à trier, {r.known} déjà présent(s)")
    return "\n".join(lines)


def total_new(results: list[SiteResult]) -> int:
    return sum(len(r.new) + len(r.unsorted) for r in results)
