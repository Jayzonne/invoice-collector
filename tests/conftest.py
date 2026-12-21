import io
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def make_pdf(*lines: str) -> bytes:
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    y = 800
    for line in lines:
        c.drawString(50, y, line)
        y -= 20
    c.save()
    return buf.getvalue()


@pytest.fixture
def pdf():
    return make_pdf


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("INVOICE_COLLECTOR_HOME", str(tmp_path / "app"))
    from invoice_collector.config import bundled_example_config, load_config

    text = bundled_example_config().read_text(encoding="utf-8")
    text = text.replace(r"'C:\LACIE\Cloud\RICHARD Jason'", repr(str(tmp_path / "cloud")))
    p = tmp_path / "config.yaml"
    p.write_text(text, encoding="utf-8")
    (tmp_path / "cloud").mkdir()
    c = load_config(p)
    c.browser_channel = "msedge" if os.name == "nt" else "chrome"
    return c
