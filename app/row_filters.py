"""Filtrage des lignes d'une table, commun à la liste, la carte et le calendrier.

Recherche globale (q), filtres par colonne et vignette sélectionnée (valeur EXACTE
de la colonne des vignettes de l'utilisateur).

Filtres par colonne (paramètres filter_<id>, répétables) : plusieurs termes pour une
même colonne se cumulent en OU, les colonnes entre elles en ET.
- liste (select) : valeur exacte, ou FILTER_EMPTY pour les cellules vides ;
- booléen : « true » (Oui) ou « false » (Non, cellules vides comprises) ;
- autres types : « contient » (relation sans colonne stockée : sur le libellé affiché).
"""
from sqlalchemy import String, cast, or_
from sqlalchemy.orm import Session

from app.models import CellValue, ColumnType, DataTable, TableColumn, TableRow, User, UserTablePref

# Valeur du paramètre « tile » désignant la vignette « (vide) »
TILE_EMPTY = "__vide__"
# Valeurs stockées considérées comme vides (« None » : résidu d'anciens imports)
EMPTY_VALUES = ("", "None")
# Valeur de filtre « (vide) » des colonnes liste
FILTER_EMPTY = "__vide__"
# Valeurs stockées lues comme « Oui » (même règle que l'affichage)
TRUE_VALUES = ("true", "True", "1")
# Types filtrés par choix dans une liste (valeur exacte) plutôt que par texte
CHOICE_TYPES = (ColumnType.SELECT, ColumnType.BOOLEAN)


def parse_col_filters(items) -> dict[str, list[str]]:
    """Filtres par colonne à partir de paires (clé, valeur) : query_params.multi_items()
    ou form.multi_items(). Renvoie {str(col_id): [termes]}, sans termes vides ni doublons.
    Les champs de filtre sont nommés filter_<col_id> pour ne pas se confondre avec les
    champs de saisie (col_<col_id>)."""
    filters: dict[str, list[str]] = {}
    for key, value in items:
        if not key.startswith("filter_") or not isinstance(value, str) or not value.strip():
            continue
        terms = filters.setdefault(key[7:], [])
        if value not in terms:
            terms.append(value)
    return filters


def filter_choices(col: TableColumn) -> list[dict]:
    """Choix proposés par le filtre d'une colonne liste ou booléenne ([] sinon)."""
    if col.col_type == ColumnType.BOOLEAN:
        return [{"value": "true", "label": "Oui"}, {"value": "false", "label": "Non"}]
    if col.col_type == ColumnType.SELECT:
        options = [o.strip() for o in (col.select_options or "").split(",") if o.strip()]
        return [{"value": o, "label": o} for o in dict.fromkeys(options)] + [
            {"value": FILTER_EMPTY, "label": "(vide)"}
        ]
    return []


def get_tiles_column(db: Session, table: DataTable, user: User, visible_cols):
    """Colonne des vignettes de l'utilisateur sur cette table, ou None
    (aucune choisie, colonne supprimée, masquée pour lui, ou de type relation)."""
    pref = db.query(UserTablePref).filter_by(user_id=user.id, table_id=table.id).first()
    if not pref or pref.tiles_col_id is None:
        return None
    return next(
        (c for c in visible_cols if c.id == pref.tiles_col_id and c.col_type != ColumnType.RELATION),
        None,
    )


def _column_contains(db: Session, col: TableColumn | None, col_id: int, text: str):
    """IDs des lignes dont la cellule de la colonne contient le texte, tel qu'affiché.

    Relation sans colonne stockée : la cellule contient l'ID de la ligne liée, la
    recherche porte donc sur le libellé (colonne affichée de la table liée, lignes
    hors corbeille, comme à l'affichage)."""
    if (
        col is not None and col.col_type == ColumnType.RELATION
        and col.related_table_id and col.related_display_col_id and not col.related_value_col_id
    ):
        linked_ids = (
            db.query(cast(CellValue.row_id, String))
            .join(TableRow, CellValue.row_id == TableRow.id)
            .filter(
                TableRow.table_id == col.related_table_id,
                TableRow.deleted_at == None,  # noqa: E711
                CellValue.column_id == col.related_display_col_id,
                CellValue.value.ilike(f"%{text}%"),
            )
        )
        return db.query(CellValue.row_id).filter(
            CellValue.column_id == col_id,
            CellValue.value.in_(linked_ids),
        ).distinct()
    return db.query(CellValue.row_id).filter(
        CellValue.column_id == col_id,
        CellValue.value.ilike(f"%{text}%"),
    ).distinct()


def _column_choice(db: Session, col: TableColumn, value: str):
    """Condition sur TableRow.id pour un choix exact (liste ou booléen)."""
    def cells(*conditions):
        return db.query(CellValue.row_id).filter(CellValue.column_id == col.id, *conditions).distinct()

    if col.col_type == ColumnType.BOOLEAN:
        if value == "false":
            # Non : tout ce qui n'est pas Oui, cellules vides comprises (comme à l'affichage)
            return ~TableRow.id.in_(cells(CellValue.value.in_(TRUE_VALUES)))
        return TableRow.id.in_(cells(CellValue.value.in_(TRUE_VALUES)))
    if value == FILTER_EMPTY:
        return ~TableRow.id.in_(cells(CellValue.value.notin_(EMPTY_VALUES)))
    return TableRow.id.in_(cells(CellValue.value == value))


def filter_rows_query(
    db: Session,
    table: DataTable,
    visible_col_ids: set[int],
    q: str = "",
    col_filters: dict | None = None,
    tiles_col=None,
    tile: str = "",
):
    """Requête des lignes actives de la table, filtrées. La vignette n'est appliquée
    que si une colonne des vignettes est fournie (sinon le paramètre est ignoré)."""
    base = db.query(TableRow).filter(TableRow.table_id == table.id, TableRow.deleted_at == None)  # noqa: E711

    if q:
        matching = db.query(CellValue.row_id).filter(
            CellValue.value.ilike(f"%{q}%"),
            CellValue.column_id.in_(visible_col_ids),
        ).distinct()
        base = base.filter(TableRow.id.in_(matching))

    cols_by_id = {c.id: c for c in table.columns}
    for col_id_str, terms in (col_filters or {}).items():
        if isinstance(terms, str):
            terms = [terms]
        terms = [str(t) for t in terms if t is not None and str(t).strip()]
        if not terms:
            continue
        try:
            col_id = int(col_id_str)
        except ValueError:
            continue
        if col_id not in visible_col_ids:
            continue
        col = cols_by_id.get(col_id)
        conditions = []
        for term in terms:
            if col is not None and col.col_type in CHOICE_TYPES:
                conditions.append(_column_choice(db, col, term))
            else:
                conditions.append(TableRow.id.in_(_column_contains(db, col, col_id, term)))
        base = base.filter(or_(*conditions))

    if tile and tiles_col is not None:
        if tile == TILE_EMPTY:
            filled = db.query(CellValue.row_id).filter(
                CellValue.column_id == tiles_col.id,
                CellValue.value.notin_(EMPTY_VALUES),
            ).distinct()
            base = base.filter(~TableRow.id.in_(filled))
        else:
            exact = db.query(CellValue.row_id).filter(
                CellValue.column_id == tiles_col.id,
                CellValue.value == tile,
            ).distinct()
            base = base.filter(TableRow.id.in_(exact))

    return base
