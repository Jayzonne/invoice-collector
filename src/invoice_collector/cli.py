"""Point d'entrée : menu interactif, collecte au démarrage et commandes."""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler

from . import __version__, credentials, notify
from .config import app_dir, ensure_config, load_config
from .install import install, is_installed, uninstall
from .state import State

log = logging.getLogger("invoice_collector")


def setup_logging(verbose: bool = False) -> None:
    logs = app_dir() / "logs"
    logs.mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    fh = RotatingFileHandler(logs / "invoice-collector.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    root.addHandler(fh)
    root.addHandler(sh)


class RunLock:
    """Empêche deux collectes en même temps (ex. démarrage + lancement manuel)."""

    def __init__(self):
        self.path = app_dir() / "run.lock"

    def __enter__(self):
        if self.path.exists() and time.time() - self.path.stat().st_mtime < 2 * 3600:
            raise SystemExit("Une collecte est déjà en cours.")
        self.path.write_text(str(os.getpid()))
        return self

    def __exit__(self, *exc):
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass


def wait_for_cloud(cfg, minutes: float = 5) -> bool:
    deadline = time.time() + minutes * 60
    while time.time() < deadline:
        if cfg.cloud_root.is_dir():
            return True
        time.sleep(15)
    return cfg.cloud_root.is_dir()


def selected_sites(cfg, only: str | None):
    sites = [s for s in cfg.sites.values() if s.enabled]
    if only:
        sites = [s for s in cfg.sites.values() if s.key == only]
        if not sites:
            raise SystemExit(f"Site inconnu : {only}. Sites : {', '.join(cfg.sites)}")
    return sites


def cmd_run(args) -> int:
    from .collector import Collector, summarize, total_new

    cfg = load_config()
    state = State()
    if args.at_startup:
        time.sleep(60)  # laisse Windows et le réseau finir de démarrer
    if not (args.force or args.site) and not state.due(cfg.min_interval_hours):
        log.info("Dernière collecte trop récente, rien à faire.")
        return 0
    if not wait_for_cloud(cfg, 5 if args.at_startup else 0.01):
        notify.toast("Invoice Collector", f"Dossier Cloud introuvable : {cfg.cloud_root}")
        return 2
    from . import external

    sites = selected_sites(cfg, args.site)
    builtin = [s for s in sites if s.engine != "camouwolf"]
    results = []
    with RunLock():
        if builtin:
            with Collector(cfg, state, headed=args.headed) as c:
                results += c.run(builtin, full=args.full)
        for site in (s for s in sites if s.engine == "camouwolf"):
            try:
                results.append(external.collect(cfg, state, site))
            except Exception as e:
                log.exception("%s : erreur", site.name)
                from .collector import SiteResult
                results.append(SiteResult(site.key, error=str(e)))
        if not args.site:
            state.mark_run()
        state.save()
    summary = summarize(results)
    log.info("Résumé :\n%s", summary)
    n = total_new(results)
    errors = [r for r in results if r.error]
    if n or errors:
        notify.toast("Invoice Collector", f"{n} document(s) rangé(s)" + (f", {len(errors)} site(s) en échec" if errors else ""))
    return 1 if errors else 0


def cmd_setup(args) -> int:
    from .collector import Collector

    cfg = load_config()
    state = State()
    from . import external

    sites = selected_sites(cfg, args.site)
    builtin = [s for s in sites if s.engine != "camouwolf"]
    with RunLock():
        if builtin:
            with Collector(cfg, state, headed=True) as c:
                for site in builtin:
                    c.learn(site)
        for site in (s for s in sites if s.engine == "camouwolf"):
            print(f"\n=== {site.name} (navigateur Camouwolf) ===")
            external.login(cfg, site)
    print("\nConfiguration terminée. Les sessions sont mémorisées dans le navigateur de l'outil.")
    return 0


def menu() -> int:
    if os.name == "nt" and not is_installed():
        print("Installation d'Invoice Collector…")
        path = install()
        print(f"Installé dans {path}\nLa collecte se lancera à chaque ouverture de session.\n")
        print(f"Vérifie d'abord le dossier Cloud dans : {ensure_config()}")
        input("Appuie sur Entrée pour configurer les sites (connexion à chaque espace client)… ")
        return cmd_setup(argparse.Namespace(site=None))
    while True:
        print(f"\nInvoice Collector {__version__}")
        print(" 1. Récupérer les factures maintenant")
        print(" 2. Configurer / reconnecter les sites")
        print(" 3. Enregistrer les identifiants d'un site (facultatif)")
        print(" 4. Ouvrir le fichier de configuration")
        print(" 5. Ouvrir le journal")
        print(" 6. Désinstaller (retirer le lancement au démarrage)")
        print(" 0. Quitter")
        choice = input("Choix : ").strip()
        if choice == "1":
            cmd_run(argparse.Namespace(at_startup=False, force=True, site=None, headed=False, full=False))
        elif choice == "2":
            cmd_setup(argparse.Namespace(site=None))
        elif choice == "3":
            cfg = load_config()
            print("Sites : " + ", ".join(cfg.sites))
            credentials.prompt_and_store(input("Site : ").strip())
        elif choice == "4":
            os.startfile(ensure_config())  # type: ignore[attr-defined]
        elif choice == "5":
            os.startfile(app_dir() / "logs" / "invoice-collector.log")  # type: ignore[attr-defined]
        elif choice == "6":
            uninstall()
        elif choice == "0":
            return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="invoice-collector", description="Récupère les factures des espaces clients et les range dans le Cloud.")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--run", action="store_true", help="lance la collecte")
    p.add_argument("--setup", action="store_true", help="connexion et choix de la page des factures pour chaque site")
    p.add_argument("--install", action="store_true", help="installe et active le lancement au démarrage")
    p.add_argument("--uninstall", action="store_true", help="retire le lancement au démarrage")
    p.add_argument("--set-credentials", metavar="SITE", help="enregistre identifiant et mot de passe d'un site")
    p.add_argument("--clear-credentials", metavar="SITE", help="supprime les identifiants d'un site")
    p.add_argument("--site", help="limite à un site (orange, totalenergies, promologis, accenture)")
    p.add_argument("--full", action="store_true", help="parcourt tout l'historique disponible")
    p.add_argument("--force", action="store_true", help="ignore le délai minimum entre deux collectes")
    p.add_argument("--headed", action="store_true", help="affiche le navigateur")
    p.add_argument("--at-startup", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--self-test", action="store_true", help="vérifie que le navigateur démarre")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)
    setup_logging(args.verbose)
    ensure_config()
    try:
        if args.self_test:
            from playwright.sync_api import sync_playwright

            channel = load_config().browser_channel or None
            with sync_playwright() as pw:
                b = pw.chromium.launch(channel=channel, headless=True)
                pg = b.new_page()
                pg.set_content("<title>ok</title>")
                print(f"Navigateur {channel} : {b.version} — {pg.title()}")
                b.close()
            return 0
        if args.install:
            print(f"Installé : {install()}")
            return 0
        if args.uninstall:
            uninstall()
            return 0
        if args.set_credentials:
            credentials.prompt_and_store(args.set_credentials)
            return 0
        if args.clear_credentials:
            credentials.clear(args.clear_credentials)
            return 0
        if args.setup:
            return cmd_setup(args)
        if args.run or args.site:
            return cmd_run(args)
        return menu()
    except SystemExit:
        raise
    except Exception:
        log.exception("Erreur inattendue")
        return 3


if __name__ == "__main__":
    sys.exit(main())
