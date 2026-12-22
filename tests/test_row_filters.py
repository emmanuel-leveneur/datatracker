"""Tests : filtres par colonne (row_filters.filter_rows_query)."""
from datetime import datetime

from app.models import CellValue, ColumnType, TableRow
from app.row_filters import FILTER_EMPTY, filter_choices, filter_rows_query, parse_col_filters
from tests.helpers import make_table


def _add_row(db, table, owner, values: dict):
    row = TableRow(table_id=table.id, created_by_id=owner.id)
    db.add(row)
    db.flush()
    for col, val in values.items():
        db.add(CellValue(row_id=row.id, column_id=col.id, value=val))
    db.commit()
    return row


def _filtered_ids(db, table, col_filters):
    visible = {c.id for c in table.columns}
    return {r.id for r in filter_rows_query(db, table, visible, col_filters=col_filters).all()}


# ── Relation ───────────────────────────────────────────────────────────────────

def _orders_linked_to_clients(db, owner, value_col=False):
    """Clients (Nom, Code) : Dupont, Martin, Martinez, Ancien (corbeille) ;
    une commande par client, liée par ID de ligne (ou par Code si value_col)."""
    clients, (nom, code) = make_table(db, owner, name="Clients", columns=[
        ("Nom", ColumnType.TEXT), ("Code", ColumnType.TEXT),
    ])
    targets = {}
    for label, c in [("Dupont", "C1"), ("Martin", "C2"), ("Martinez", "C3"), ("Ancien", "C4")]:
        targets[label] = _add_row(db, clients, owner, {nom: label, code: c})
    targets["Ancien"].deleted_at = datetime.utcnow()

    orders, (ref, client) = make_table(db, owner, name="Commandes", columns=[
        ("Réf", ColumnType.TEXT), ("Client", ColumnType.RELATION),
    ])
    client.related_table_id = clients.id
    client.related_display_col_id = nom.id
    if value_col:
        client.related_value_col_id = code.id
    db.commit()

    order_ids = {}
    for label, target in targets.items():
        stored = (f"C{list(targets).index(label) + 1}" if value_col else str(target.id))
        order_ids[label] = _add_row(db, orders, owner, {ref: f"CMD-{label}", client: stored}).id
    return orders, client, order_ids, targets


def test_relation_filter_matches_displayed_label(db, admin_user):
    orders, client, ids, _ = _orders_linked_to_clients(db, admin_user)
    assert _filtered_ids(db, orders, {str(client.id): "martin"}) == {ids["Martin"], ids["Martinez"]}
    assert _filtered_ids(db, orders, {str(client.id): "Dupont"}) == {ids["Dupont"]}


def test_relation_filter_no_longer_matches_stored_row_id(db, admin_user):
    orders, client, _, targets = _orders_linked_to_clients(db, admin_user)
    # Avant la correction, taper l'ID de la ligne liée (invisible à l'écran) filtrait dessus
    assert _filtered_ids(db, orders, {str(client.id): str(targets["Dupont"].id)}) == set()


def test_relation_filter_ignores_trashed_linked_rows(db, admin_user):
    orders, client, _, _ = _orders_linked_to_clients(db, admin_user)
    assert _filtered_ids(db, orders, {str(client.id): "Ancien"}) == set()


def test_relation_with_stored_value_column_filters_on_stored_value(db, admin_user):
    # related_value_col_id défini : la cellule contient déjà une valeur lisible (le code)
    orders, client, ids, _ = _orders_linked_to_clients(db, admin_user, value_col=True)
    assert _filtered_ids(db, orders, {str(client.id): "C2"}) == {ids["Martin"]}


def test_relation_filter_through_rows_endpoint(admin_client, db, admin_user):
    orders, client, _, _ = _orders_linked_to_clients(db, admin_user)
    html = admin_client.get(f"/tables/{orders.id}/rows", params={f"filter_{client.id}": "martin"}).text
    assert "CMD-Martin" in html and "CMD-Martinez" in html
    assert "CMD-Dupont" not in html


def test_text_filter_still_contains_case_insensitive(db, admin_user):
    table, (ville,) = make_table(db, admin_user, name="Villes", columns=[("Ville", ColumnType.TEXT)])
    paris = _add_row(db, table, admin_user, {ville: "Paris"}).id
    paris2 = _add_row(db, table, admin_user, {ville: "Paris 2"}).id
    _add_row(db, table, admin_user, {ville: "Lyon"})
    assert _filtered_ids(db, table, {str(ville.id): "paris"}) == {paris, paris2}


# ── Plusieurs termes par colonne (badges) ──────────────────────────────────────

def _villes(db, owner):
    table, (ville, statut, actif) = make_table(db, owner, name="Sites", columns=[
        ("Ville", ColumnType.TEXT), ("Statut", ColumnType.SELECT), ("Actif", ColumnType.BOOLEAN),
    ])
    statut.select_options = "Ouvert, Fermé,En travaux"
    db.commit()
    ids = {
        "paris": _add_row(db, table, owner, {ville: "Paris", statut: "Ouvert", actif: "true"}).id,
        "lyon": _add_row(db, table, owner, {ville: "Lyon", statut: "Fermé", actif: "false"}).id,
        "nice": _add_row(db, table, owner, {ville: "Nice", statut: "Ouvert ", actif: "1"}).id,
        "brest": _add_row(db, table, owner, {ville: "Brest"}).id,   # statut et actif vides
    }
    return table, ville, statut, actif, ids


def test_parse_col_filters_keeps_every_term():
    items = [("filter_3", "Paris"), ("filter_3", "Lyon"), ("filter_3", "Paris"), ("filter_4", " "),
             ("q", "x"), ("col_3", "y"), ("filter_5", "Oui")]
    assert parse_col_filters(items) == {"3": ["Paris", "Lyon"], "5": ["Oui"]}


def test_text_terms_of_one_column_are_or(db, admin_user):
    table, ville, _, _, ids = _villes(db, admin_user)
    assert _filtered_ids(db, table, {str(ville.id): ["par", "LYO"]}) == {ids["paris"], ids["lyon"]}


def test_columns_are_combined_with_and(db, admin_user):
    table, ville, statut, _, ids = _villes(db, admin_user)
    filters = {str(ville.id): ["Paris", "Lyon"], str(statut.id): ["Fermé"]}
    assert _filtered_ids(db, table, filters) == {ids["lyon"]}


def test_select_filter_is_exact(db, admin_user):
    table, _, statut, _, ids = _villes(db, admin_user)
    # « Ouvert » ne correspond ni à « Ouvert  » (espace) ni à un « contient »
    assert _filtered_ids(db, table, {str(statut.id): ["Ouvert"]}) == {ids["paris"]}
    assert _filtered_ids(db, table, {str(statut.id): ["Ouv"]}) == set()
    assert _filtered_ids(db, table, {str(statut.id): ["Ouvert", "Fermé"]}) == {ids["paris"], ids["lyon"]}


def test_select_filter_empty_choice(db, admin_user):
    table, _, statut, _, ids = _villes(db, admin_user)
    assert _filtered_ids(db, table, {str(statut.id): [FILTER_EMPTY]}) == {ids["brest"]}
    assert _filtered_ids(db, table, {str(statut.id): [FILTER_EMPTY, "Fermé"]}) == {ids["brest"], ids["lyon"]}


def test_boolean_filter_yes_no(db, admin_user):
    table, _, _, actif, ids = _villes(db, admin_user)
    assert _filtered_ids(db, table, {str(actif.id): ["true"]}) == {ids["paris"], ids["nice"]}
    # Non : tout ce qui n'est pas Oui, cellules vides comprises (comme à l'affichage)
    assert _filtered_ids(db, table, {str(actif.id): ["false"]}) == {ids["lyon"], ids["brest"]}
    assert _filtered_ids(db, table, {str(actif.id): ["true", "false"]}) == set(ids.values())


def test_filter_choices(db, admin_user):
    _, ville, statut, actif, _ = _villes(db, admin_user)
    assert filter_choices(ville) == []
    assert [c["value"] for c in filter_choices(statut)] == ["Ouvert", "Fermé", "En travaux", FILTER_EMPTY]
    assert [c["label"] for c in filter_choices(actif)] == ["Oui", "Non"]


def test_rows_endpoint_accepts_repeated_filters(admin_client, db, admin_user):
    table, ville, _, _, _ = _villes(db, admin_user)
    html = admin_client.get(
        f"/tables/{table.id}/rows", params=[(f"filter_{ville.id}", "Paris"), (f"filter_{ville.id}", "Nice")]
    ).text
    assert "Paris" in html and "Nice" in html
    assert "Lyon" not in html and "Brest" not in html


def test_detail_page_renders_badges_and_choices(admin_client, db, admin_user):
    table, ville, statut, actif, _ = _villes(db, admin_user)
    html = admin_client.get(
        f"/tables/{table.id}", params=[(f"filter_{ville.id}", "Paris"), (f"filter_{actif.id}", "true")]
    ).text
    assert f'<input type="hidden" name="filter_{ville.id}" value="Paris">' in html
    # Badge du booléen affiché avec son libellé
    assert 'data-value="true"><span class="colf-badge-label" title="Oui">Oui</span>' in html
    assert f'data-col-id="{statut.id}"' in html and '"value": "En travaux"' in html
