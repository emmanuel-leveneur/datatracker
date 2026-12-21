"""Tests : logos et icônes de l'application (app/static/brand/)."""
import email
from email import policy

from fastapi.testclient import TestClient

from app import email_utils
from app.models import ColumnType
from tests.helpers import make_table

BRAND_FILES = (
    "logo-horizontal-fond-sombre.png", "logo-horizontal.png", "logo-vertical.png",
    "icone-128.png", "favicon-32.png", "favicon.ico", "apple-touch-icon.png",
)


# ── Fichiers servis ────────────────────────────────────────────────────────────

def test_brand_files_are_served(client: TestClient):
    for name in BRAND_FILES:
        resp = client.get(f"/static/brand/{name}")
        assert resp.status_code == 200, name
        assert resp.content, name


def test_root_icons_for_browsers_and_ios(client: TestClient):
    # Demandés sans lecture du HTML, y compris sans session
    resp = client.get("/favicon.ico")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/x-icon"
    for path in ("/apple-touch-icon.png", "/apple-touch-icon-precomposed.png"):
        resp = client.get(path)
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "image/png"


# ── Pages ──────────────────────────────────────────────────────────────────────

def test_pages_declare_favicons_and_navbar_logo(admin_client: TestClient):
    html = admin_client.get("/tables/").text
    assert 'rel="icon" href="/static/brand/favicon.ico?v=' in html
    assert 'rel="apple-touch-icon" href="/static/brand/apple-touch-icon.png?v=' in html
    assert 'src="/static/brand/logo-horizontal-fond-sombre.png?v=' in html
    assert 'alt="DataTracker"' in html


def test_auth_pages_show_vertical_logo(client: TestClient):
    for path in ("/auth/login", "/auth/register", "/auth/forgot-password"):
        resp = client.get(path)
        assert resp.status_code == 200, path
        assert 'src="/static/brand/logo-vertical.png?v=' in resp.text, path


def test_error_page_shows_icon(admin_client: TestClient):
    resp = admin_client.get("/tables/999999")
    assert resp.status_code == 404
    assert 'src="/static/brand/icone-128.png?v=' in resp.text


def test_rgpd_report_shows_light_logo(admin_client: TestClient, db, admin_user):
    table, _ = make_table(db, admin_user, columns=[("Nom", ColumnType.TEXT)])
    html = admin_client.get(f"/tables/{table.id}/export/rgpd").text
    assert 'src="/static/brand/logo-horizontal.png?v=' in html
    assert 'rel="icon"' in html


# ── Emails ─────────────────────────────────────────────────────────────────────

def _share_eml(brand_title="DataTracker"):
    raw = email_utils.build_row_share_eml(
        ["dest@example.com"], "moi@example.com", "Moi", "Chantiers", 1, 7, "Bonjour",
        columns=[], cells={}, brand_title=brand_title,
    )
    return email.message_from_bytes(raw, policy=policy.default)


def _inline_images(msg):
    return {
        part["Content-ID"]: part for part in msg.walk()
        if part.get_content_type() == "image/png" and part["Content-ID"]
    }


def test_share_eml_embeds_header_logo():
    msg = _share_eml()
    html = msg.get_body(("html",)).get_content()
    assert 'src="cid:dt-logo"' in html
    images = _inline_images(msg)
    assert set(images) == {"<dt-logo>"}
    logo = images["<dt-logo>"]
    assert logo.get_content_disposition() == "inline"
    assert logo.get_content() == (email_utils._BRAND_DIR / "logo-horizontal-fond-sombre.png").read_bytes()
    # Le HTML et son image sont regroupés (multipart/related) dans l'alternative texte / HTML
    assert any(p.get_content_type() == "multipart/related" for p in msg.walk())
    assert msg.get_body(("plain",)) is not None


def test_share_eml_custom_title_keeps_text_without_logo():
    msg = _share_eml(brand_title="Mairie <Test>")
    html = msg.get_body(("html",)).get_content()
    assert "Mairie &lt;Test&gt;" in html
    assert "cid:dt-logo" not in html
    assert _inline_images(msg) == {}


def test_html_part_without_logo_stays_plain_html():
    part = email_utils._html_part("<p>Bonjour</p>")
    assert part.get_content_type() == "text/html"


def test_reset_email_uses_light_logo():
    body = email_utils._RESET_HTML.format(username="alice", reset_url="https://x/reset")
    part = email_utils._html_part(body)
    assert part.get_content_type() == "multipart/related"
    cids = [p["Content-ID"] for p in part.walk() if p.get_content_type() == "image/png"]
    assert cids == ["<dt-logo-clair>"]


def test_all_blue_header_templates_reference_the_logo():
    for name in ("_HEADER", "_SHARE_HTML", "_CONFIRM_HTML"):
        assert 'src="cid:dt-logo"' in getattr(email_utils, name), name
