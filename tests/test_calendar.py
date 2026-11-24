"""Tests : vue Calendrier — endpoint /events et détection des colonnes DATE/DATETIME."""
from app.models import CellValue, ColumnType, TableRow
from tests.helpers import make_table


def _make_dated_table(db, owner):
    """Table avec une colonne texte + une colonne DATE, 2 lignes datées + 1 sans date."""
    table, cols = make_table(db, owner, name="DatedTable", columns=[
        ("Nom", ColumnType.TEXT),
        ("Echeance", ColumnType.DATE),
    ])
    col_nom, col_date = cols
    for nom, date_val in [("Alice", "2026-03-10"), ("Bob", "2026-03-15")]:
        row = TableRow(table_id=table.id, created_by_id=owner.id)
        db.add(row)
        db.flush()
        db.add(CellValue(row_id=row.id, column_id=col_nom.id, value=nom))
        db.add(CellValue(row_id=row.id, column_id=col_date.id, value=date_val))
    # Ligne sans date renseignée : ne doit jamais apparaître dans les events
    row_no_date = TableRow(table_id=table.id, created_by_id=owner.id)
    db.add(row_no_date)
    db.flush()
    db.add(CellValue(row_id=row_no_date.id, column_id=col_nom.id, value="Sans date"))
    db.commit()
    return table, cols


def test_events_returns_dated_rows(admin_client, db, admin_user):
    table, cols = _make_dated_table(db, admin_user)
    col_date = cols[1]

    resp = admin_client.get(f"/tables/{table.id}/events", params={"date_col": col_date.id})

    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 2
    starts = {e["start"] for e in data}
    assert starts == {"2026-03-10", "2026-03-15"}


def test_events_title_uses_other_column(admin_client, db, admin_user):
    table, cols = _make_dated_table(db, admin_user)
    col_date = cols[1]

    resp = admin_client.get(f"/tables/{table.id}/events", params={"date_col": col_date.id})

    titles = {e["title"] for e in resp.json()}
    assert titles == {"Alice", "Bob"}


def test_events_carries_row_id_for_click_through(admin_client, db, admin_user):
    table, cols = _make_dated_table(db, admin_user)
    col_date = cols[1]

    resp = admin_client.get(f"/tables/{table.id}/events", params={"date_col": col_date.id})

    for event in resp.json():
        assert event["row_id"] == event["id"]


def test_events_filter_q(admin_client, db, admin_user):
    table, cols = _make_dated_table(db, admin_user)
    col_date = cols[1]

    resp = admin_client.get(f"/tables/{table.id}/events", params={"date_col": col_date.id, "q": "Alice"})

    data = resp.json()
    assert len(data) == 1
    assert data[0]["title"] == "Alice"


def test_events_filter_column(admin_client, db, admin_user):
    table, cols = _make_dated_table(db, admin_user)
    col_nom, col_date = cols

    resp = admin_client.get(
        f"/tables/{table.id}/events",
        params={"date_col": col_date.id, f"filter_{col_nom.id}": "Bob"},
    )

    data = resp.json()
    assert len(data) == 1
    assert data[0]["title"] == "Bob"


def test_events_invalid_date_col_returns_empty(admin_client, db, admin_user):
    """date_col pointant vers une colonne TEXT (pas DATE/DATETIME) -> liste vide, pas d'erreur 500."""
    table, cols = _make_dated_table(db, admin_user)
    col_nom = cols[0]

    resp = admin_client.get(f"/tables/{table.id}/events", params={"date_col": col_nom.id})

    assert resp.status_code == 200
    assert resp.json() == []


def test_events_unknown_date_col_returns_empty(admin_client, db, admin_user):
    table, _ = _make_dated_table(db, admin_user)

    resp = admin_client.get(f"/tables/{table.id}/events", params={"date_col": 999999})

    assert resp.status_code == 200
    assert resp.json() == []


def test_events_forbidden_without_access(user_client, db, admin_user):
    table, cols = _make_dated_table(db, admin_user)
    col_date = cols[1]

    resp = user_client.get(f"/tables/{table.id}/events", params={"date_col": col_date.id})

    assert resp.status_code == 403


def test_table_detail_exposes_date_cols_for_calendar_toggle(admin_client, db, admin_user):
    table, _ = _make_dated_table(db, admin_user)

    resp = admin_client.get(f"/tables/{table.id}")

    assert resp.status_code == 200
    assert 'id="btn-calendar-view"' in resp.text


def test_table_detail_hides_calendar_toggle_without_date_column(admin_client, db, admin_user):
    table, _ = make_table(db, admin_user, name="NoDate", columns=[("Texte", ColumnType.TEXT)])

    resp = admin_client.get(f"/tables/{table.id}")

    assert 'id="btn-calendar-view"' not in resp.text


# ── Blocs d'affichage personnels du calendrier ──────────────────────────────

from app.models import CalendarBlock, ColumnPermission, PermissionLevel, TablePermission  # noqa: E402


def _make_period_table(db, owner):
    """Table Nom / Client / Debut / Fin (+ une colonne relation) avec 3 lignes :
    une période sur plusieurs jours, une ligne sans fin, une ligne dont la fin précède le début."""
    table, cols = make_table(db, owner, name="Periodes", columns=[
        ("Nom", ColumnType.TEXT),
        ("Client", ColumnType.TEXT),
        ("Debut", ColumnType.DATE),
        ("Fin", ColumnType.DATE),
        ("Lien", ColumnType.RELATION),
    ])
    col_nom, col_client, col_debut, col_fin, _ = cols
    for nom, client, debut, fin in [
        ("Chantier", "ACME", "2026-03-10", "2026-03-12"),
        ("Visite", "", "2026-03-20", ""),
        ("Erreur", "Globex", "2026-04-10", "2026-04-01"),
    ]:
        row = TableRow(table_id=table.id, created_by_id=owner.id)
        db.add(row)
        db.flush()
        db.add(CellValue(row_id=row.id, column_id=col_nom.id, value=nom))
        db.add(CellValue(row_id=row.id, column_id=col_client.id, value=client))
        db.add(CellValue(row_id=row.id, column_id=col_debut.id, value=debut))
        db.add(CellValue(row_id=row.id, column_id=col_fin.id, value=fin))
    db.commit()
    return table, cols


def _share(db, table, user, level=PermissionLevel.READ):
    db.add(TablePermission(table_id=table.id, user_id=user.id, level=level))
    db.commit()


def _events_by_name(resp, table):
    return {e["title"]: e for e in resp.json()}


# ── /events : date de fin et libellé ──

def test_events_end_col_makes_inclusive_period(admin_client, db, admin_user):
    """La fin saisie est inclusive : FullCalendar reçoit le lendemain (fin exclusive)."""
    table, (col_nom, _, col_debut, col_fin, _) = _make_period_table(db, admin_user)

    resp = admin_client.get(f"/tables/{table.id}/events", params={
        "date_col": col_debut.id, "end_col": col_fin.id, "label_col": col_nom.id,
    })

    events = _events_by_name(resp, table)
    assert events["Chantier"]["start"] == "2026-03-10"
    assert events["Chantier"]["end"] == "2026-03-13"


def test_events_without_end_value_is_single_day(admin_client, db, admin_user):
    table, (col_nom, _, col_debut, col_fin, _) = _make_period_table(db, admin_user)

    resp = admin_client.get(f"/tables/{table.id}/events", params={
        "date_col": col_debut.id, "end_col": col_fin.id, "label_col": col_nom.id,
    })

    assert "end" not in _events_by_name(resp, table)["Visite"]


def test_events_end_before_start_is_ignored(admin_client, db, admin_user):
    table, (col_nom, _, col_debut, col_fin, _) = _make_period_table(db, admin_user)

    resp = admin_client.get(f"/tables/{table.id}/events", params={
        "date_col": col_debut.id, "end_col": col_fin.id, "label_col": col_nom.id,
    })

    erreur = _events_by_name(resp, table)["Erreur"]
    assert erreur["start"] == "2026-04-10"
    assert "end" not in erreur


def test_events_end_col_not_a_date_is_ignored(admin_client, db, admin_user):
    table, (col_nom, col_client, col_debut, _, _) = _make_period_table(db, admin_user)

    resp = admin_client.get(f"/tables/{table.id}/events", params={
        "date_col": col_debut.id, "end_col": col_client.id, "label_col": col_nom.id,
    })

    assert resp.status_code == 200
    assert all("end" not in e for e in resp.json())


def test_events_datetime_end_is_kept_as_is(admin_client, db, admin_user):
    table, cols = make_table(db, admin_user, name="Rdv", columns=[
        ("Debut", ColumnType.DATETIME), ("Fin", ColumnType.DATETIME),
    ])
    row = TableRow(table_id=table.id, created_by_id=admin_user.id)
    db.add(row)
    db.flush()
    db.add(CellValue(row_id=row.id, column_id=cols[0].id, value="2026-05-01T09:00"))
    db.add(CellValue(row_id=row.id, column_id=cols[1].id, value="2026-05-01T11:30"))
    db.commit()

    resp = admin_client.get(f"/tables/{table.id}/events", params={
        "date_col": cols[0].id, "end_col": cols[1].id,
    })

    assert resp.json()[0]["end"] == "2026-05-01T11:30"


def test_events_label_col_sets_title(admin_client, db, admin_user):
    table, (_, col_client, col_debut, _, _) = _make_period_table(db, admin_user)

    resp = admin_client.get(f"/tables/{table.id}/events", params={
        "date_col": col_debut.id, "label_col": col_client.id,
    })

    titles = {e["title"] for e in resp.json()}
    # "Visite" n'a pas de client : repli sur le numéro de ligne
    assert {"ACME", "Globex"} <= titles
    assert len([t for t in titles if t.startswith("#")]) == 1


def test_events_hidden_label_col_falls_back_to_automatic_title(user_client, db, admin_user, regular_user):
    table, (_, col_client, col_debut, _, _) = _make_period_table(db, admin_user)
    _share(db, table, regular_user)
    db.add(ColumnPermission(column_id=col_client.id, user_id=regular_user.id, hidden=True))
    db.commit()

    resp = user_client.get(f"/tables/{table.id}/events", params={
        "date_col": col_debut.id, "label_col": col_client.id,
    })

    assert {e["title"] for e in resp.json()} == {"Chantier", "Visite", "Erreur"}


# ── /calendar-blocks ──

def test_blocks_default_block_created_on_first_load(admin_client, db, admin_user):
    table, (_, _, col_debut, _, _) = _make_period_table(db, admin_user)

    resp = admin_client.get(f"/tables/{table.id}/calendar-blocks")

    assert resp.status_code == 200
    data = resp.json()
    assert len(data["blocks"]) == 1
    block = data["blocks"][0]
    assert block["date_col_id"] == col_debut.id
    assert block["date_col_name"] == "Debut"
    assert block["end_col_id"] is None and block["label_col_id"] is None
    assert block["color"] == data["palette"][0]
    assert block["visible"] is True
    # Deuxième chargement : pas de nouveau bloc par défaut
    assert len(admin_client.get(f"/tables/{table.id}/calendar-blocks").json()["blocks"]) == 1


def test_blocks_none_without_date_column(admin_client, db, admin_user):
    table, _ = make_table(db, admin_user, name="NoDate", columns=[("Texte", ColumnType.TEXT)])

    resp = admin_client.get(f"/tables/{table.id}/calendar-blocks")

    assert resp.json()["blocks"] == []
    assert admin_client.post(f"/tables/{table.id}/calendar-blocks", json={}).status_code == 400


def test_blocks_create_picks_unused_date_col_and_color(admin_client, db, admin_user):
    table, (_, _, col_debut, col_fin, _) = _make_period_table(db, admin_user)
    first = admin_client.get(f"/tables/{table.id}/calendar-blocks").json()["blocks"][0]

    resp = admin_client.post(f"/tables/{table.id}/calendar-blocks", json={})

    assert resp.status_code == 200
    block = resp.json()
    assert block["date_col_id"] == col_fin.id
    assert block["color"] != first["color"]


def test_blocks_create_with_fields(admin_client, db, admin_user):
    table, (col_nom, _, col_debut, col_fin, _) = _make_period_table(db, admin_user)

    resp = admin_client.post(f"/tables/{table.id}/calendar-blocks", json={
        "date_col_id": col_debut.id, "end_col_id": col_fin.id,
        "label_col_id": col_nom.id, "color": "#16a34a",
    })

    block = resp.json()
    assert (block["date_col_id"], block["end_col_id"], block["label_col_id"], block["color"]) == \
        (col_debut.id, col_fin.id, col_nom.id, "#16a34a")


def test_blocks_update_fields_and_reset_to_none(admin_client, db, admin_user):
    table, (col_nom, _, _, col_fin, _) = _make_period_table(db, admin_user)
    block = admin_client.get(f"/tables/{table.id}/calendar-blocks").json()["blocks"][0]
    url = f"/tables/{table.id}/calendar-blocks/{block['id']}"

    resp = admin_client.patch(url, json={"end_col_id": col_fin.id, "label_col_id": col_nom.id, "color": "#DC2626"})
    assert resp.status_code == 200
    assert resp.json()["end_col_id"] == col_fin.id
    assert resp.json()["color"] == "#dc2626"

    resp = admin_client.patch(url, json={"end_col_id": None, "visible": False})
    data = resp.json()
    assert data["end_col_id"] is None
    assert data["label_col_id"] == col_nom.id  # champ non envoyé : inchangé
    assert data["visible"] is False


def test_blocks_update_rejects_invalid_values(admin_client, db, admin_user):
    table, (col_nom, _, _, _, col_lien) = _make_period_table(db, admin_user)
    block = admin_client.get(f"/tables/{table.id}/calendar-blocks").json()["blocks"][0]
    url = f"/tables/{table.id}/calendar-blocks/{block['id']}"

    assert admin_client.patch(url, json={"date_col_id": col_nom.id}).status_code == 400
    assert admin_client.patch(url, json={"end_col_id": col_nom.id}).status_code == 400
    assert admin_client.patch(url, json={"label_col_id": col_lien.id}).status_code == 400
    assert admin_client.patch(url, json={"label_col_id": 999999}).status_code == 400
    assert admin_client.patch(url, json={"color": "#123456"}).status_code == 400
    assert admin_client.patch(url, json={"date_col_id": None}).status_code == 400


def test_blocks_delete(admin_client, db, admin_user):
    table, _ = _make_period_table(db, admin_user)
    admin_client.get(f"/tables/{table.id}/calendar-blocks")
    extra = admin_client.post(f"/tables/{table.id}/calendar-blocks", json={}).json()

    resp = admin_client.delete(f"/tables/{table.id}/calendar-blocks/{extra['id']}")

    assert resp.status_code == 200
    ids = [b["id"] for b in admin_client.get(f"/tables/{table.id}/calendar-blocks").json()["blocks"]]
    assert extra["id"] not in ids


def test_blocks_are_personal(user_client, db, admin_user, regular_user):
    """Les blocs d'un autre utilisateur ne sont ni listés, ni modifiables, ni supprimables."""
    table, (_, _, col_debut, col_fin, _) = _make_period_table(db, admin_user)
    _share(db, table, regular_user)
    other = CalendarBlock(user_id=admin_user.id, table_id=table.id, date_col_id=col_fin.id, color="#dc2626")
    db.add(other)
    db.commit()

    blocks = user_client.get(f"/tables/{table.id}/calendar-blocks").json()["blocks"]
    assert [b["date_col_id"] for b in blocks] == [col_debut.id]  # son propre bloc par défaut

    url = f"/tables/{table.id}/calendar-blocks/{other.id}"
    assert user_client.patch(url, json={"visible": False}).status_code == 404
    assert user_client.delete(url).status_code == 404
    db.refresh(other)
    assert other.visible is True


def test_blocks_read_permission_is_enough(user_client, db, admin_user, regular_user):
    table, _ = _make_period_table(db, admin_user)
    _share(db, table, regular_user, PermissionLevel.READ)

    assert user_client.post(f"/tables/{table.id}/calendar-blocks", json={}).status_code == 200


def test_blocks_forbidden_without_access(user_client, db, admin_user):
    table, _ = _make_period_table(db, admin_user)

    assert user_client.get(f"/tables/{table.id}/calendar-blocks").status_code == 403
    assert user_client.post(f"/tables/{table.id}/calendar-blocks", json={}).status_code == 403


def test_blocks_hidden_columns(user_client, db, admin_user, regular_user):
    """Colonne masquée : refusée à l'enregistrement, et un bloc qui l'utilisait n'est plus listé."""
    table, (_, _, col_debut, col_fin, _) = _make_period_table(db, admin_user)
    _share(db, table, regular_user)
    own = CalendarBlock(user_id=regular_user.id, table_id=table.id, date_col_id=col_fin.id, color="#2563eb")
    db.add(own)
    db.add(ColumnPermission(column_id=col_fin.id, user_id=regular_user.id, hidden=True))
    db.commit()

    blocks = user_client.get(f"/tables/{table.id}/calendar-blocks").json()["blocks"]
    assert blocks == []

    resp = user_client.post(f"/tables/{table.id}/calendar-blocks", json={"end_col_id": col_fin.id})
    assert resp.status_code == 400
    resp = user_client.post(f"/tables/{table.id}/calendar-blocks", json={})
    assert resp.json()["date_col_id"] == col_debut.id


def test_blocks_limit(admin_client, db, admin_user):
    from app.routers.tables import CALENDAR_MAX_BLOCKS
    table, _ = _make_period_table(db, admin_user)
    for _ in range(CALENDAR_MAX_BLOCKS):
        assert admin_client.post(f"/tables/{table.id}/calendar-blocks", json={}).status_code == 200

    assert admin_client.post(f"/tables/{table.id}/calendar-blocks", json={}).status_code == 400


def test_blocks_removed_when_table_purged(admin_client, db, admin_user):
    from datetime import datetime
    table, _ = _make_period_table(db, admin_user)
    admin_client.get(f"/tables/{table.id}/calendar-blocks")
    table.deleted_at = datetime.now()
    db.commit()
    table_id = table.id

    resp = admin_client.post(f"/tables/{table_id}/delete-permanent", follow_redirects=False)

    assert resp.status_code == 303
    assert db.query(CalendarBlock).filter_by(table_id=table_id).count() == 0


def test_table_detail_renders_calendar_block_bar(admin_client, db, admin_user):
    table, _ = _make_period_table(db, admin_user)

    resp = admin_client.get(f"/tables/{table.id}")

    assert 'id="calendar-blocks"' in resp.text
    assert 'id="calendar-block-panel"' in resp.text
    assert 'id="calendar-date-col-select"' not in resp.text
