"""Tests : logos et icônes de l'application (app/static/brand/)."""
from fastapi.testclient import TestClient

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

