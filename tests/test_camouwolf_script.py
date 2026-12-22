"""Script myPeopleDoc : testé avec Chrome/Edge à la place de Camouwolf (même API Playwright)."""
import os
import shutil
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from conftest import make_pdf

ENGINE = "msedge" if os.name == "nt" else "chrome"
pytestmark = pytest.mark.skipif(os.name != "nt" and not shutil.which("google-chrome"), reason="Chrome requis")

PAY = {
    "/doc/1": make_pdf("BULLETIN DE PAIE", "Periode du 01/04/2026 au 30/04/2026", "Net a payer 2000"),
    "/doc/2": make_pdf("BULLETIN DE PAIE", "Periode du 01/05/2026 au 31/05/2026", "Net a payer 2000"),
}
DOCS = """<html><body><h1>Mes documents</h1>
<a href="/doc/1" target="_blank">Bulletin de paie avril 2026</a>
<button onclick="location.href='/doc/2'">Télécharger mai</button>
</body></html>"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="text/html; charset=utf-8", headers=()):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body if isinstance(body, bytes) else body.encode())

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/login":
            return self._send(200, '<form method="post"><input type="email" name="u"><input type="password" name="p">'
                                   '<button>Log in</button></form>')
        if path == "/auth":  # simule la connexion faite par l'utilisateur
            return self._send(302, "", headers=[("Location", "/documents"), ("Set-Cookie", "s=1; Path=/; Max-Age=3600")])
        if "s=1" not in (self.headers.get("Cookie") or ""):
            return self._send(302, "", headers=[("Location", "/login")])
        if path == "/documents":
            return self._send(200, DOCS)
        if path in PAY:
            return self._send(200, PAY[path], "application/pdf")
        return self._send(404, "")


@pytest.fixture
def site_url():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.fixture
def script(monkeypatch, tmp_path):
    monkeypatch.setenv("INVOICE_COLLECTOR_HOME", str(tmp_path / "app"))
    monkeypatch.setenv("IC_ENGINE", ENGINE)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import peopledoc_camouwolf as m

    return m


def _authenticate(profile: Path, url: str):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(str(profile), channel=ENGINE, headless=True)
        ctx.pages[0].goto(url + "/auth")
        ctx.close()


def test_script_login_required_then_download(script, site_url, tmp_path, capsys):
    (script.home() / "documents_url.txt").write_text(site_url + "/documents")
    assert script.main(["--run", "--out", str(tmp_path / "out")]) == script.EXIT_LOGIN_REQUIRED
    assert '"login_required"' in capsys.readouterr().out

    _authenticate(script.home() / "profile", site_url)
    assert script.main(["--run", "--out", str(tmp_path / "out")]) == 0
    import json
    res = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert len(res["files"]) == 2 and res["known"] == 0

    known = tmp_path / "known.txt"
    known.write_text("\n".join(f["sha256"] for f in res["files"]))
    assert script.main(["--run", "--out", str(tmp_path / "out2"), "--known", str(known)]) == 0
    res2 = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert res2["files"] == [] and res2["known"] == 2


def test_external_collect_files_payslips(cfg, script, site_url, monkeypatch, tmp_path):
    from invoice_collector import credentials, external
    from invoice_collector.state import State

    monkeypatch.setattr(credentials, "get", lambda s: None)
    site = cfg.sites["accenture"]
    assert site.engine == "camouwolf"
    site.camouwolf_python = sys.executable
    (script.home() / "documents_url.txt").write_text(site_url + "/documents")
    _authenticate(script.home() / "profile", site_url)
    state = State(tmp_path / "state.json")
    res = external.collect(cfg, state, site)
    assert res.error is None, res.error
    assert sorted(p.name for p in res.new) == ["[2026-04-28] Bulletin de paie.pdf", "[2026-05-28] Bulletin de paie.pdf"]
    assert all("[2026-20XX] Accenture" in str(p) for p in res.new)
    # deuxième passage : rien de nouveau
    res2 = external.collect(cfg, state, site)
    assert not res2.new and res2.known >= 2
