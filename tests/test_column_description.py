import io

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine, text

import app.database as database
from app.models import (
    COLUMN_DESCRIPTION_MAX_LENGTH, ActivityLog, ColumnType, DataTable, TableRow,
    clean_column_description,
)
from tests.helpers import make_table


def _table_with_described_column(db, owner, description="Format : AAAA-NNN"):
    table, cols = make_table(db, owner, name="Chantiers", columns=[
        ("Référence", ColumnType.TEXT), ("Commune", ColumnType.TEXT),
    ])
    cols[0].description = description
    db.commit()
    return table, cols


# ── Normalisation ──────────────────────────────────────────────────────────────

def test_clean_column_description_single_line_trimmed_and_truncated():
    assert clean_column_description("  ligne 1\r\n  ligne 2\t ") == "ligne 1 ligne 2"
    assert clean_column_description(None) == ""
    assert len(clean_column_description("x" * 400)) == COLUMN_DESCRIPTION_MAX_LENGTH


# ── Migration ──────────────────────────────────────────────────────────────────

def test_migration_adds_description_column(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'ancienne.db'}")
    database.Base.metadata.create_all(bind=engine)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE table_columns DROP COLUMN description"))
    monkeypatch.setattr(database, "engine", engine)

    database._run_migrations()

    with engine.connect() as conn:
        cols = {row[1]: row for row in conn.execute(text("PRAGMA table_info(table_columns)"))}
    assert "description" in cols
    engine.dispose()


# ── Saisie : création et modification de table ────────────────────────────────

def test_create_table_saves_descriptions_aligned_with_columns(admin_client: TestClient, db):
    resp = admin_client.post("/tables/create", data={
        "name": "AvecAide",
        "col_names": ["Référence", "Commune", "Date"],
        "col_types": ["text", "text", "date"],
        "col_options": ["", "", ""],
        "col_descriptions": ["Format : AAAA-NNN", "", "  Date de\nvisite  "],
    })
    assert resp.status_code == 303
    table = db.query(DataTable).filter_by(name="AvecAide").first()
    assert [c.description for c in table.columns] == ["Format : AAAA-NNN", "", "Date de visite"]


def test_create_table_without_descriptions_field(admin_client: TestClient, db):
    resp = admin_client.post("/tables/create", data={
        "name": "SansAide",
        "col_names": ["A"],
        "col_types": ["text"],
        "col_options": [""],
    })
    assert resp.status_code == 303
    table = db.query(DataTable).filter_by(name="SansAide").first()
    assert table.columns[0].description == ""


def test_create_table_truncates_long_description(admin_client: TestClient, db):
    admin_client.post("/tables/create", data={
        "name": "Longue",
        "col_names": ["A"],
        "col_types": ["text"],
        "col_options": [""],
        "col_descriptions": ["y" * 500],
    })
    table = db.query(DataTable).filter_by(name="Longue").first()
    assert len(table.columns[0].description) == COLUMN_DESCRIPTION_MAX_LENGTH


def test_edit_table_updates_description_follows_reorder_and_logs(admin_client: TestClient, db, admin_user):
    table, (ref, commune) = _table_with_described_column(db, admin_user)

    # Colonnes soumises dans l'ordre inverse : chaque description suit sa colonne
    resp = admin_client.post(f"/tables/{table.id}/edit", data={
        "name": "Chantiers",
        "col_ids": [str(commune.id), str(ref.id)],
        "col_names": ["Commune", "Référence"],
        "col_types": ["text", "text"],
        "col_options": ["", ""],
        "col_descriptions": ["Commune INSEE", "Format : AAAA-NNNN"],
    })
    assert resp.status_code == 303
    db.expire_all()
    assert db.get(type(ref), ref.id).description == "Format : AAAA-NNNN"
    assert db.get(type(commune), commune.id).description == "Commune INSEE"

    log = db.query(ActivityLog).filter_by(action="edit_table", table_id=table.id).one()
    assert 'Description "Référence" : "Format : AAAA-NNN" → "Format : AAAA-NNNN"' in log.details
    assert 'Description "Commune" : "" → "Commune INSEE"' in log.details


def test_edit_table_without_descriptions_field_keeps_existing(admin_client: TestClient, db, admin_user):
    table, (ref, commune) = _table_with_described_column(db, admin_user)

    resp = admin_client.post(f"/tables/{table.id}/edit", data={
        "name": "Chantiers renommée",
        "col_ids": [str(ref.id), str(commune.id)],
        "col_names": ["Référence", "Commune"],
        "col_types": ["text", "text"],
        "col_options": ["", ""],
    })
    assert resp.status_code == 303
    db.expire_all()
    assert db.get(type(ref), ref.id).description == "Format : AAAA-NNN"
    log = db.query(ActivityLog).filter_by(action="edit_table", table_id=table.id).one()
    assert 'Description "' not in log.details


def test_edit_form_prefills_and_opens_existing_description(admin_client: TestClient, db, admin_user):
    table, _ = _table_with_described_column(db, admin_user)
    html = admin_client.get(f"/tables/{table.id}/edit").text
    assert 'value="Format : AAAA-NNN"' in html
    assert html.count('name="col_descriptions"') == 3  # 2 colonnes + modèle JS
    assert 'class="col-desc-field basis-full' in html          # décrite : dépliée
    assert 'class="col-desc-field hidden basis-full' in html   # vide : repliée


# ── Affichage ──────────────────────────────────────────────────────────────────

def test_table_header_shows_help_icon_only_for_described_columns(admin_client: TestClient, db, admin_user):
    table, _ = _table_with_described_column(db, admin_user)
    html = admin_client.get(f"/tables/{table.id}").text
    assert html.count('class="dt-col-help"') == 1
    assert 'data-col-help="Format : AAAA-NNN"' in html
    assert "/static/js/column_help.js" in html


def test_description_is_html_escaped(admin_client: TestClient, db, admin_user):
    table, _ = _table_with_described_column(db, admin_user, description='<script>alert(1)</script> "x"')
    html = admin_client.get(f"/tables/{table.id}").text
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &#34;x&#34;" in html


def test_row_forms_and_detail_show_description(admin_client: TestClient, db, admin_user):
    table, _ = _table_with_described_column(db, admin_user)
    row = TableRow(table_id=table.id, created_by_id=admin_user.id)
    db.add(row)
    db.commit()

    edit_html = admin_client.get(f"/tables/{table.id}/rows/{row.id}/edit").text
    assert 'class="dt-col-hint' in edit_html
    assert "Format : AAAA-NNN" in edit_html

    detail_html = admin_client.get(f"/tables/{table.id}/rows/{row.id}/detail").text
    assert 'data-col-help="Format : AAAA-NNN"' in detail_html


def test_static_help_assets_are_served(admin_client: TestClient):
    assert admin_client.get("/static/js/column_help.js").status_code == 200
    assert admin_client.get("/static/css/column_help.css").status_code == 200


def test_excel_export_adds_header_note(admin_client: TestClient, db, admin_user):
    table, _ = _table_with_described_column(db, admin_user)
    resp = admin_client.get(f"/tables/{table.id}/export/excel")
    assert resp.status_code == 200
    ws = load_workbook(io.BytesIO(resp.content)).active
    assert ws["A1"].value == "Référence"
    assert ws["A1"].comment.text == "Format : AAAA-NNN"
    assert ws["B1"].comment is None


def test_rgpd_report_shows_description(admin_client: TestClient, db, admin_user):
    table, _ = _table_with_described_column(db, admin_user)
    resp = admin_client.get(f"/tables/{table.id}/export/rgpd")
    assert resp.status_code == 200
    assert "Format : AAAA-NNN" in resp.text
