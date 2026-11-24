"""Filtrage des lignes d'une table, commun à la liste, la carte et le calendrier.

Recherche globale (q), filtres par colonne (« contient ») et vignette sélectionnée
(valeur EXACTE de la colonne des vignettes de l'utilisateur).
"""
from sqlalchemy.orm import Session

from app.models import CellValue, ColumnType, DataTable, TableRow, User, UserTablePref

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

    for col_id_str, filter_val in (col_filters or {}).items():
        if not filter_val or not str(filter_val).strip():
            continue
        try:
            col_id = int(col_id_str)
        except ValueError:
            continue
        if col_id not in visible_col_ids:
            continue
        col_match = db.query(CellValue.row_id).filter(
            CellValue.column_id == col_id,
            CellValue.value.ilike(f"%{filter_val}%"),
        ).distinct()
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
