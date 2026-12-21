"""Filtrage des lignes d'une table, commun à la liste, la carte et le calendrier.

Recherche globale (q), filtres par colonne (« contient ») et vignette sélectionnée
(valeur EXACTE de la colonne des vignettes de l'utilisateur).
"""
from sqlalchemy import String, cast
from sqlalchemy.orm import Session

from app.models import CellValue, ColumnType, DataTable, TableColumn, TableRow, User, UserTablePref

# Valeur du paramètre « tile » désignant la vignette « (vide) »
TILE_EMPTY = "__vide__"
# Valeurs stockées considérées comme vides (« None » : résidu d'anciens imports)
EMPTY_VALUES = ("", "None")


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
    for col_id_str, filter_val in (col_filters or {}).items():
        if not filter_val or not str(filter_val).strip():
            continue
        try:
            col_id = int(col_id_str)
        except ValueError:
            continue
        if col_id not in visible_col_ids:
            continue
        col_match = _column_contains(db, cols_by_id.get(col_id), col_id, filter_val)
        base = base.filter(TableRow.id.in_(col_match))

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
