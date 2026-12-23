"""Tests : vignettes (filtre rapide par valeur exacte d'une colonne, réglage personnel)."""
import re
from datetime import datetime

from app.models import (
    CellValue, ColumnPermission, ColumnType, PermissionLevel, TablePermission, TableRow, UserTablePref,
)
from tests.helpers import make_table


def _make_city_table(db, owner):
    """Nom / Ville / Statut (select) / Actif (bool) / Date / Lat / Lon / Lien.
    Ville : 2 × Paris, 1 × « Paris 2 » (piège du « contient »), 1 × Lyon, 1 vide."""
    table, cols = make_table(db, owner, name="Villes", columns=[
        ("Nom", ColumnType.TEXT),
        ("Ville", ColumnType.TEXT),
        ("Statut", ColumnType.SELECT),
        ("Actif", ColumnType.BOOLEAN),
        ("Date", ColumnType.DATE),
        ("Lat", ColumnType.LATITUDE),
        ("Lon", ColumnType.LONGITUDE),
        ("Lien", ColumnType.RELATION),
    ])
    cols[2].select_options = "À faire, En cours, Terminé"
    data = [
        ("Alice", "Paris", "En cours", "true", "2026-03-01"),
        ("Bob", "Paris", "À faire", "false", "2026-03-02"),
        ("Chloé", "Paris 2", "En cours", "true", "2026-03-03"),
        ("David", "Lyon", "Bloqué", "true", "2026-03-04"),
        ("Emma", "", "", "false", "2026-03-05"),
    ]
    for nom, ville, statut, actif, date in data:
        row = TableRow(table_id=table.id, created_by_id=owner.id)
        db.add(row)
        db.flush()
        for col, val in zip(cols, (nom, ville, statut, actif, date, "48.8", "2.3")):
            db.add(CellValue(row_id=row.id, column_id=col.id, value=val))
    db.commit()
    return table, {c.name: c for c in cols}


def _set_tiles(client, table, col):
    return client.put(f"/tables/{table.id}/tiles/column", json={"col_id": col.id if col else None})


def _share(db, table, user):
    db.add(TablePermission(table_id=table.id, user_id=user.id, level=PermissionLevel.READ))
    db.commit()


def _tiles(client, table, **params):
    return client.get(f"/tables/{table.id}/tiles", params=params).json()



# ── Choix de la colonne ──

def test_set_tiles_column_and_reset(admin_client, db, admin_user):
    table, c = _make_city_table(db, admin_user)

    assert _set_tiles(admin_client, table, c["Ville"]).status_code == 200
    pref = db.query(UserTablePref).filter_by(user_id=admin_user.id, table_id=table.id).one()
    assert pref.tiles_col_id == c["Ville"].id

    assert _set_tiles(admin_client, table, None).status_code == 200
    db.refresh(pref)
    assert pref.tiles_col_id is None


def test_set_tiles_column_rejects_invalid(admin_client, db, admin_user):
    table, c = _make_city_table(db, admin_user)

    assert _set_tiles(admin_client, table, c["Lien"]).status_code == 400
    resp = admin_client.put(f"/tables/{table.id}/tiles/column", json={"col_id": 999999})
    assert resp.status_code == 400


def test_set_tiles_column_rejects_hidden_column(user_client, db, admin_user, regular_user):
    table, c = _make_city_table(db, admin_user)
    _share(db, table, regular_user)
    db.add(ColumnPermission(column_id=c["Ville"].id, user_id=regular_user.id, hidden=True))
    db.commit()

    assert _set_tiles(user_client, table, c["Ville"]).status_code == 400


def test_tiles_column_is_personal(user_client, db, admin_user, regular_user):
    """Le réglage de l'admin ne s'applique pas à un autre utilisateur."""
    table, c = _make_city_table(db, admin_user)
    _share(db, table, regular_user)
    db.add(UserTablePref(user_id=admin_user.id, table_id=table.id, tiles_col_id=c["Ville"].id))
    db.commit()

    assert _tiles(user_client, table)["column"] is None
    assert _set_tiles(user_client, table, c["Statut"]).status_code == 200  # lecture seule suffit
    assert _tiles(user_client, table)["column"]["name"] == "Statut"
    admin_pref = db.query(UserTablePref).filter_by(user_id=admin_user.id, table_id=table.id).one()
    assert admin_pref.tiles_col_id == c["Ville"].id


def test_tiles_forbidden_without_access(user_client, db, admin_user):
    table, c = _make_city_table(db, admin_user)

    assert user_client.get(f"/tables/{table.id}/tiles").status_code == 403
    assert user_client.get(f"/tables/{table.id}/tiles/columns").status_code == 403
    assert _set_tiles(user_client, table, c["Ville"]).status_code == 403


# ── Calcul des vignettes ──

def test_tiles_without_column(admin_client, db, admin_user):
    table, _ = _make_city_table(db, admin_user)

    assert _tiles(admin_client, table) == {"column": None, "total": 0, "items": [], "more": 0}


def test_tiles_counts_sorted_with_empty_last(admin_client, db, admin_user):
    table, c = _make_city_table(db, admin_user)
    _set_tiles(admin_client, table, c["Ville"])

    data = _tiles(admin_client, table)

    assert data["column"]["name"] == "Ville"
    assert data["total"] == 5
    assert [(it["label"], it["count"]) for it in data["items"]] == [
        ("Paris", 2), ("Lyon", 1), ("Paris 2", 1), ("(vide)", 1),
    ]
    assert data["items"][-1]["value"] == "__vide__"


def test_tiles_select_follows_options_order_including_zero(admin_client, db, admin_user):
    table, c = _make_city_table(db, admin_user)
    _set_tiles(admin_client, table, c["Statut"])

    items = _tiles(admin_client, table)["items"]

    # Options dans l'ordre (Terminé à 0), puis valeur hors options, puis vide
    assert [(it["value"], it["count"]) for it in items] == [
        ("À faire", 1), ("En cours", 2), ("Terminé", 0), ("Bloqué", 1), ("__vide__", 1),
    ]


def test_tiles_boolean_labels(admin_client, db, admin_user):
    table, c = _make_city_table(db, admin_user)
    _set_tiles(admin_client, table, c["Actif"])

    items = _tiles(admin_client, table)["items"]

    assert [(it["value"], it["label"], it["count"]) for it in items] == [
        ("true", "Oui", 3), ("false", "Non", 2),
    ]


def test_tiles_counts_follow_search_and_filters(admin_client, db, admin_user):
    table, c = _make_city_table(db, admin_user)
    _set_tiles(admin_client, table, c["Ville"])

    data = _tiles(admin_client, table, **{f"filter_{c['Statut'].id}": "En cours"})
    assert data["total"] == 2
    assert {(it["label"], it["count"]) for it in data["items"]} == {("Paris", 1), ("Paris 2", 1)}

    data = _tiles(admin_client, table, q="Bob")
    assert [(it["label"], it["count"]) for it in data["items"]] == [("Paris", 1)]


def test_tiles_ignore_selected_tile(admin_client, db, admin_user):
    """Les nombres ne dépendent pas de la vignette sélectionnée."""
    table, c = _make_city_table(db, admin_user)
    _set_tiles(admin_client, table, c["Ville"])

    assert _tiles(admin_client, table, tile="Lyon")["total"] == 5


def test_tiles_hidden_column_disappears(user_client, db, admin_user, regular_user):
    table, c = _make_city_table(db, admin_user)
    _share(db, table, regular_user)
    db.add(UserTablePref(user_id=regular_user.id, table_id=table.id, tiles_col_id=c["Ville"].id))
    db.add(ColumnPermission(column_id=c["Ville"].id, user_id=regular_user.id, hidden=True))
    db.commit()

    assert _tiles(user_client, table)["column"] is None


def test_tiles_limit(admin_client, db, admin_user):
    from app.routers.tables import TILES_MAX
    table, cols = make_table(db, admin_user, name="Beaucoup", columns=[("Code", ColumnType.TEXT)])
    for i in range(TILES_MAX + 5):
        row = TableRow(table_id=table.id, created_by_id=admin_user.id)
        db.add(row)
        db.flush()
        db.add(CellValue(row_id=row.id, column_id=cols[0].id, value=f"V{i:03d}"))
    db.commit()
    _set_tiles(admin_client, table, cols[0])

    data = _tiles(admin_client, table)

    assert len(data["items"]) == TILES_MAX
    assert data["more"] == 5


def test_tiles_columns_lists_candidates(admin_client, db, admin_user):
    table, c = _make_city_table(db, admin_user)
    _set_tiles(admin_client, table, c["Ville"])

    data = admin_client.get(f"/tables/{table.id}/tiles/columns").json()

    names = [col["name"] for col in data["columns"]]
    assert "Lien" not in names
    assert names[:2] == ["Actif", "Statut"]  # select / oui-non en premier, peu de valeurs d'abord
    ville = next(col for col in data["columns"] if col["name"] == "Ville")
    assert ville["distinct"] == 3 and ville["suitable"] is True
    assert data["current"] == c["Ville"].id


# ── Filtrage par vignette (liste, page, carte, calendrier) ──

def test_rows_filtered_by_exact_tile(admin_client, db, admin_user):
    """« Paris » ne doit pas ramener « Paris 2 » (valeur exacte, pas « contient »)."""
    table, c = _make_city_table(db, admin_user)
    _set_tiles(admin_client, table, c["Ville"])

    resp = admin_client.get(f"/tables/{table.id}/rows", params={"tile": "Paris"})

    assert "Alice" in resp.text and "Bob" in resp.text
    assert "Chloé" not in resp.text and "David" not in resp.text
    assert "2 ligne(s)" in resp.text


def test_rows_filtered_by_empty_tile(admin_client, db, admin_user):
    table, c = _make_city_table(db, admin_user)
    _set_tiles(admin_client, table, c["Ville"])

    resp = admin_client.get(f"/tables/{table.id}/rows", params={"tile": "__vide__"})

    assert "Emma" in resp.text and "Alice" not in resp.text
    assert "1 ligne(s)" in resp.text


def test_rows_tile_combined_with_column_filter(admin_client, db, admin_user):
    table, c = _make_city_table(db, admin_user)
    _set_tiles(admin_client, table, c["Ville"])

    resp = admin_client.get(f"/tables/{table.id}/rows", params={
        "tile": "Paris", f"filter_{c['Statut'].id}": "À faire",
    })

    assert "Bob" in resp.text and "Alice" not in resp.text


def test_rows_tile_ignored_without_tiles_column(admin_client, db, admin_user):
    table, _ = _make_city_table(db, admin_user)

    resp = admin_client.get(f"/tables/{table.id}/rows", params={"tile": "Paris"})

    assert "5 ligne(s)" in resp.text


def test_table_detail_applies_tile_and_renders_bar(admin_client, db, admin_user):
    table, c = _make_city_table(db, admin_user)
    _set_tiles(admin_client, table, c["Ville"])

    resp = admin_client.get(f"/tables/{table.id}", params={"tile": "Lyon"})

    assert "1 ligne(s)" in resp.text
    assert 'id="tiles-bar"' in resp.text
    assert 'id="tile-input" name="tile" value="Lyon"' in resp.text
    # Bouton « Réinitialiser » de la ligne de filtres : actif avec une vignette
    button = resp.text.split('id="reset-filters-btn"', 1)[1].split(">", 1)[0]
    assert not re.search(r"\sdisabled\s", button)   # attribut, pas les classes disabled:…


def test_row_action_keeps_tile_filter(admin_client, db, admin_user):
    """Une action HTMX (ici mise à la corbeille) réaffiche la liste avec la vignette."""
    table, c = _make_city_table(db, admin_user)
    _set_tiles(admin_client, table, c["Ville"])
    bob = db.query(TableRow).filter_by(table_id=table.id).order_by(TableRow.id).all()[1]

    resp = admin_client.post(
        f"/tables/{table.id}/rows/{bob.id}/delete",
        data={"tile": "Paris"}, headers={"HX-Request": "true"},
    )

    assert "Alice" in resp.text and "Chloé" not in resp.text
    assert "1 ligne(s)" in resp.text


def test_geojson_and_events_apply_tile(admin_client, db, admin_user):
    table, c = _make_city_table(db, admin_user)
    _set_tiles(admin_client, table, c["Ville"])

    geo = admin_client.get(f"/tables/{table.id}/geojson", params={"tile": "Paris"}).json()
    assert len(geo["features"]) == 2

    events = admin_client.get(f"/tables/{table.id}/events", params={
        "date_col": c["Date"].id, "label_col": c["Nom"].id, "tile": "Lyon",
    }).json()
    assert [e["title"] for e in events] == ["David"]


# ── Nettoyage ──

def test_prefs_removed_when_table_purged(admin_client, db, admin_user):
    table, c = _make_city_table(db, admin_user)
    _set_tiles(admin_client, table, c["Ville"])
    table.deleted_at = datetime.now()
    db.commit()
    table_id = table.id

    resp = admin_client.post(f"/tables/{table_id}/delete-permanent", follow_redirects=False)

    assert resp.status_code == 303
    assert db.query(UserTablePref).filter_by(table_id=table_id).count() == 0


def test_prefs_removed_when_user_deleted(admin_client, db, admin_user, regular_user):
    table, c = _make_city_table(db, admin_user)
    db.add(UserTablePref(user_id=regular_user.id, table_id=table.id, tiles_col_id=c["Ville"].id))
    db.commit()
    user_id = regular_user.id

    resp = admin_client.post(f"/admin/users/{user_id}/delete", follow_redirects=False)

    assert resp.status_code == 303
    assert db.query(UserTablePref).filter_by(user_id=user_id).count() == 0
