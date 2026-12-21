"""Tests : filtres par colonne (row_filters.filter_rows_query)."""
from datetime import datetime

from app.models import CellValue, ColumnType, TableRow
from app.row_filters import filter_rows_query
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
