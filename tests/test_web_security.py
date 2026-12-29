"""Web hardening for a local, unauthenticated app: escaped report Markdown, Host and Origin checks."""

from __future__ import annotations

from fastapi.testclient import TestClient

from fixed_income_lab.web.app import app, render_markdown


def test_report_markdown_renders_raw_html_as_text():
    out = render_markdown("> note\n\n| a |\n|---|\n| <script>alert(1)</script> |\n\n[x](javascript:alert(1)) "
                          "[ok](https://example.org)")
    assert "<script>" not in out and "&lt;script&gt;" in out
    assert "javascript:" not in out and 'href="https://example.org"' in out
    assert "<blockquote>" in out and "<table>" in out  # ordinary report Markdown still renders


def test_cross_site_post_and_foreign_host_are_refused(seeded):
    c = TestClient(app)
    form = {"provider": "X", "product_name": "Y", "category": "high_yield_savings", "rate": "4", "convention":
            "bank_apy", "observation_date": "2026-12-16", "source_reference": "test"}
    r = c.post("/cash", data=form, headers={"origin": "https://evil.example"}, follow_redirects=False)
    assert r.status_code == 403
    assert c.get("/", headers={"host": "attacker.example"}).status_code == 400
    assert c.get("/valuation").status_code == 200  # same-origin use is unaffected
