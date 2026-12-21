from datetime import date

from invoice_collector.filing import place, sha256
from invoice_collector.pdfinfo import find_date, is_pdf, parse_date, pdf_text


def test_parse_dates():
    assert parse_date("12/01/2026") == date(2026, 1, 12)
    assert parse_date("3 février 2025") == date(2025, 2, 3)
    assert parse_date("1er mars 2024") == date(2024, 3, 1)
    assert parse_date("31/02/2025") is None


def test_site_pattern_wins_over_first_date():
    text = "Client depuis le 01/01/2019\nFacture du 05/03/2026\nEcheance 20/03/2026"
    assert find_date(text, [r"(?i)facture du\s+(\d{1,2}/\d{1,2}/\d{4})"]) == date(2026, 3, 5)
    assert find_date(text, []) == date(2019, 1, 1)


def test_pdf_roundtrip(pdf):
    data = pdf("Facture du 12/01/2026", "Offre Livebox Fibre")
    assert is_pdf(data) and not is_pdf(b"<html>")
    assert "Livebox" in pdf_text(data)


def test_orange_internet_and_mobile(cfg, pdf):
    s = cfg.sites["orange"]
    p1 = place(cfg, s, pdf("Facture du 02/03/2026", "Livebox Fibre"), "x.pdf")
    p2 = place(cfg, s, pdf("Facture du 22/03/2026", "Forfait mobile 5G"), "y.pdf")
    assert p1.recognized and p1.path.name == "[2026-03-02] Facture internet.pdf"
    assert p1.path.parent.name == "2026" and "[2025-02-02] Orange" in str(p1.path)
    assert p2.path.name == "[2026-03-22] Facture mobile.pdf"


def test_payslip_and_quittance_names(cfg, pdf):
    p = place(cfg, cfg.sites["accenture"],
              pdf("BULLETIN DE PAIE", "Periode du 01/04/2026 au 30/04/2026", "Net a payer 2000"), "b.pdf")
    assert p.path.name == "[2026-04-28] Bulletin de paie.pdf"
    assert "[2026-20XX] Accenture" in str(p.path)
    q = place(cfg, cfg.sites["promologis"], pdf("QUITTANCE DE LOYER", "Periode du 01/05/2026 au 31/05/2026"), "q.pdf")
    assert q.path.name == "[2026-05-01] Quittance du loyer.pdf"


def test_unrecognized_goes_to_inbox(cfg, pdf):
    p = place(cfg, cfg.sites["promologis"], pdf("Document sans date"), "doc 42.pdf", today=date(2026, 12, 21))
    assert not p.recognized
    assert p.path.parent == cfg.inbox_dir
    assert p.path.name == "[2026-12-21] Promologis - doc 42.pdf"


def test_never_overwrites(cfg, pdf):
    s = cfg.sites["totalenergies"]
    data = pdf("Facture du 12/02/2026")
    first = place(cfg, s, data, "f.pdf").path
    first.parent.mkdir(parents=True)
    first.write_bytes(b"autre")
    second = place(cfg, s, data, "f.pdf").path
    assert second.name == "[2026-02-12] Facture electricite 2.pdf"
    assert sha256(data) != sha256(b"autre")
