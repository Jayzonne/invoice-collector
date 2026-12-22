"""Faux espace client local : connexion en 2 étapes, puis 4 façons différentes de livrer un PDF."""
import os
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from conftest import make_pdf
from invoice_collector import credentials
from invoice_collector.collector import Collector
from invoice_collector.state import State

pytestmark = pytest.mark.skipif(os.name != "nt" and not shutil.which("google-chrome"), reason="Chrome requis")

PDFS = {
    "/f/jan.pdf": make_pdf("Facture du 02/01/2026", "Livebox Fibre"),
    "/f/feb": make_pdf("Facture du 02/02/2026", "Livebox Fibre"),
    "/f/mob": make_pdf("Facture du 22/01/2026", "Forfait mobile"),
    "/f/mar": make_pdf("Facture du 02/03/2026", "Livebox Fibre"),
    "/f/old.pdf": make_pdf("Facture du 02/12/2025", "Livebox Fibre"),
}

LIST = """<html><body><h1>Mes factures</h1>
<a href="/f/jan.pdf">Télécharger la facture de janvier</a>
<button onclick="fetch('/f/feb').then(r=>r.blob()).then(b=>{const a=document.createElement('a');
 a.href=URL.createObjectURL(b);a.download='feb.pdf';document.body.appendChild(a);a.click();})">PDF février</button>
<a href="/view?f=mob" target="_blank">Voir la facture mobile</a>
<button onclick="location.href='/f/mar'">Télécharger mars</button>
<a href="/f/old.pdf">Télécharger décembre</a>
<a href="/aide">Aide</a>
</body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="text/html; charset=utf-8", headers=()):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body if isinstance(body, bytes) else body.encode())

    def logged(self):
        return "session=ok" in (self.headers.get("Cookie") or "")

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/login":
            step2 = "step=2" in self.path
            form = ('<form method="post" action="/login"><input type="password" name="p"></form>' if step2 else
                    '<form method="get" action="/login"><input type="hidden" name="step" value="2">'
                    '<input type="email" name="u"></form>')
            return self._send(200, f"<html><body>{form}</body></html>")
        if not self.logged():
            return self._send(302, "", headers=[("Location", "/login")])
        if path == "/factures":
            return self._send(200, LIST)
        if path == "/view":
            return self._send(200, PDFS["/f/" + self.path.split("f=")[1]], "application/pdf")
        if path in PDFS:
            return self._send(200, PDFS[path], "application/pdf")
        return self._send(404, "non")

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self._send(302, "", headers=[("Location", "/factures"), ("Set-Cookie", "session=ok; Path=/; Max-Age=3600")])


@pytest.fixture
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_full_flow(cfg, server, tmp_path, monkeypatch, pdf):
    monkeypatch.setattr(credentials, "get", lambda site: ("moi@example.com", "secret"))
    site = cfg.sites["orange"]
    site.start_url = server + "/factures"
    site.login_markers = ["/login"]
    # décembre 2025 est déjà dans le Cloud : il ne doit pas être re-téléchargé
    known = cfg.cloud_root / "06 - Telecom et abonnements" / "[2025-02-02] Orange" / "Facture" / "2025"
    known.mkdir(parents=True)
    (known / "[2025-12-02] Facture internet.pdf").write_bytes(PDFS["/f/old.pdf"])

    state = State(tmp_path / "state.json")
    with Collector(cfg, state, headed=False, profile_dir=tmp_path / "profile") as c:
        res = c.run([site], full=True)[0]

    assert res.error is None, res.error
    names = sorted(p.name for p in res.new)
    assert names == ["[2026-01-02] Facture internet.pdf", "[2026-01-22] Facture mobile.pdf",
                     "[2026-02-02] Facture internet.pdf", "[2026-03-02] Facture internet.pdf"], names
    assert all("2026" == p.parent.name for p in res.new)
    assert res.known >= 1 and not res.unsorted

    # 2e passage : tout est connu, rien de nouveau, la session (cookie) est réutilisée
    monkeypatch.setattr(credentials, "get", lambda site: None)
    with Collector(cfg, state, headed=False, profile_dir=tmp_path / "profile") as c:
        res2 = c.run([site])[0]
    assert res2.error is None and not res2.new and res2.known >= cfg.stop_after_known
