import re
from fastapi import APIRouter, Body, Depends, Form, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlalchemy import delete as sa_delete, func as sa_func, select, update as sa_update
from sqlalchemy.orm import Session, subqueryload
from app.activity import log_action
from app.database import get_db
from app.dependencies import can_access_table, get_current_user, get_table_or_404, is_table_owner
from app.import_utils import infer_column_type, normalize_value, MAX_ROWS
from app.row_filters import TILE_EMPTY, EMPTY_VALUES, filter_rows_query, get_tiles_column
from app.models import (
    ActivityLog, Alert, AlertNotification, CalendarBlock, CellValue, ColumnType, DataTable, SyncAuthType,
    TableColumn, TableFavorite, TableOwner, TablePermission, TableRow, TableSync, User, UserTablePref,
    clean_column_description,
)

router = APIRouter(prefix="/tables", tags=["tables"])
templates = Jinja2Templates(directory="app/templates")

COLUMN_TYPES = [e.value for e in ColumnType]


@router.get("/", response_class=HTMLResponse)
def list_tables(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.is_admin:
        tables = db.query(DataTable).filter(DataTable.deleted_at == None).order_by(DataTable.created_at.desc()).all()
        trashed_tables = db.query(DataTable).filter(DataTable.deleted_at != None).order_by(DataTable.deleted_at.desc()).all()
    else:
        owned_ids = [r[0] for r in db.query(TableOwner.table_id).filter_by(user_id=user.id).all()]
        owned = db.query(DataTable).filter(DataTable.id.in_(owned_ids), DataTable.deleted_at == None).all()
        shared_ids = [r[0] for r in db.query(TablePermission.table_id).filter_by(user_id=user.id).all()]
        shared = db.query(DataTable).filter(DataTable.id.in_(shared_ids), DataTable.deleted_at == None).all()
        seen = {t.id for t in owned}
        tables = owned + [t for t in shared if t.id not in seen]
        trashed_tables = db.query(DataTable).filter(
            DataTable.id.in_(owned_ids), DataTable.deleted_at != None
        ).order_by(DataTable.deleted_at.desc()).all()

    favorite_ids = {
        f.table_id for f in db.query(TableFavorite).filter_by(user_id=user.id).all()
    }
    favorites = [t for t in tables if t.id in favorite_ids]

    if user.is_admin:
        admin_owned_ids = {r[0] for r in db.query(TableOwner.table_id).filter_by(user_id=user.id).all()}
        owner_table_ids = admin_owned_ids
    else:
        owner_table_ids = set(owned_ids)

    # Nombre d'utilisateurs ayant une permission explicite sur chaque table
    shared_counts = {t.id: len(t.permissions) for t in tables}

    # Niveau d'accès de l'utilisateur sur les tables dont il n'est pas propriétaire
    user_perm_levels: dict[int, str] = {}
    for t in tables:
        if t.id not in owner_table_ids:
            tp = next((p for p in t.permissions if p.user_id == user.id), None)
            if tp:
                user_perm_levels[t.id] = tp.level.value

    # Nom du premier propriétaire de chaque table (pour les tables partagées)
    table_owner_names: dict[int, str] = {}
    for t in tables:
        if t.id not in owner_table_ids and t.co_owners:
            owner_obj = t.co_owners[0]
            if owner_obj.user:
                table_owner_names[t.id] = owner_obj.user.email.split("@")[0]

    return templates.TemplateResponse(
        request, "tables/list.html",
        {
            "user": user,
            "tables": tables,
            "favorites": favorites,
            "favorite_ids": favorite_ids,
            "trashed_tables": trashed_tables,
            "owner_table_ids": owner_table_ids,
            "shared_counts": shared_counts,
            "user_perm_levels": user_perm_levels,
            "table_owner_names": table_owner_names,
        },
    )


@router.post("/{table_id}/favorite")
def toggle_favorite(
    table_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    table = db.get(DataTable, table_id)
    if not table:
        raise HTTPException(status_code=404)
    fav = db.query(TableFavorite).filter_by(user_id=user.id, table_id=table_id).first()
    if fav:
        db.delete(fav)
    else:
        db.add(TableFavorite(user_id=user.id, table_id=table_id))
    db.commit()
    return RedirectResponse(url="/tables/", status_code=status.HTTP_303_SEE_OTHER)


def _all_tables_json(db: Session, user: User, exclude_id: int | None = None) -> str:
    """Sérialise les tables accessibles par l'utilisateur (min. lecture) avec leurs colonnes."""
    import json
    tables = db.query(DataTable).filter(DataTable.deleted_at == None).all()
    return json.dumps([
        {
            "id": t.id,
            "name": t.name,
            "columns": [
                {"id": c.id, "name": c.name}
                for c in sorted(t.columns, key=lambda c: c.order)
                if c.col_type.value != "relation"  # évite les relations circulaires
            ],
        }
        for t in tables
        if t.id != exclude_id and can_access_table(t, user, db)
    ])


@router.get("/create", response_class=HTMLResponse)
def create_table_page(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return templates.TemplateResponse(
        request, "tables/create.html",
        {"user": user, "column_types": COLUMN_TYPES, "all_tables_json": _all_tables_json(db, user)},
    )


@router.post("/create")
def create_table(
    request: Request,
    name: str = Form(...),
    description: str = Form(""),
    col_names: list[str] = Form(default=[]),
    col_types: list[str] = Form(default=[]),
    col_required: list[str] = Form(default=[]),
    col_unique: list[str] = Form(default=[]),
    col_personal_data: list[str] = Form(default=[]),
    col_options: list[str] = Form(default=[]),
    col_descriptions: list[str] = Form(default=[]),
    col_related_table_ids: list[str] = Form(default=[]),
    col_related_display_col_ids: list[str] = Form(default=[]),
    col_related_value_col_ids: list[str] = Form(default=[]),
    dpo_declared: str = Form(default=""),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    table = DataTable(name=name, description=description, created_by_id=user.id,
                      dpo_declared=bool(dpo_declared))
    db.add(table)
    db.flush()
    db.add(TableOwner(table_id=table.id, user_id=user.id))

    required_set = set(col_required)
    unique_set = set(col_unique)
    personal_data_set = set(col_personal_data)
    for i, (cname, ctype) in enumerate(zip(col_names, col_types)):
        cname = cname.strip()
        if not cname:
            continue
        options = col_options[i] if i < len(col_options) else ""
        # Champ texte toujours soumis (même replié) : l'index reste aligné sur col_names
        col_description = clean_column_description(col_descriptions[i] if i < len(col_descriptions) else "")
        rel_table_id = None
        rel_display_col_id = None
        rel_value_col_id = None
        if ctype == "relation":
            try:
                rel_table_id = int(col_related_table_ids[i]) if i < len(col_related_table_ids) and col_related_table_ids[i] else None
                rel_display_col_id = int(col_related_display_col_ids[i]) if i < len(col_related_display_col_ids) and col_related_display_col_ids[i] else None
                rel_value_col_id = int(col_related_value_col_ids[i]) if i < len(col_related_value_col_ids) and col_related_value_col_ids[i] else None
            except (ValueError, IndexError):
                pass
        col = TableColumn(
            table_id=table.id,
            name=cname,
            col_type=ColumnType(ctype),
            order=i,
            required=(str(i) in required_set),
            is_unique=(str(i) in unique_set),
            is_personal_data=(str(i) in personal_data_set),
            select_options=options,
            description=col_description,
            related_table_id=rel_table_id,
            related_display_col_id=rel_display_col_id,
            related_value_col_id=rel_value_col_id,
        )
        db.add(col)
    log_action(db, user, "create_table", "table",
               resource_id=table.id, resource_name=table.name,
               details=f"{len(col_names)} colonne(s)", table_id=table.id)
    db.commit()
    return RedirectResponse(url=f"/tables/{table.id}", status_code=status.HTTP_303_SEE_OTHER)


PAGE_SIZE = 25  # taille de page par défaut
ALLOWED_PAGE_SIZES = [25, 50, 100, 250, 500]


# ── Wizard : créer une table depuis un webservice ──────────────────────────

_WS_AUTH_TYPES = [e.value for e in SyncAuthType]
_WS_PREVIEW_ROWS = 5


def _ws_detect_fields(url, auth_type, auth_value, auth_header, response_path):
    import httpx
    import types
    from app.sync_service import _build_headers, _resolve_path
    from app.models import SyncAuthType as SAT
    tmp = types.SimpleNamespace(
        auth_type=SAT(auth_type) if auth_type in _WS_AUTH_TYPES else SAT.NONE,
        auth_value=auth_value,
        auth_header=auth_header or "X-API-Key",
    )
    headers = _build_headers(tmp)
    try:
        resp = httpx.get(url, headers=headers, timeout=30, follow_redirects=True)
        resp.raise_for_status()
    except httpx.HTTPStatusError as e:
        raise ValueError(f"Erreur HTTP {e.response.status_code} — {e.response.text[:200]}")
    except httpx.RequestError as e:
        raise ValueError(f"Erreur réseau : {e}")
    try:
        raw = resp.json()
    except Exception:
        raise ValueError("La réponse n'est pas du JSON valide.")
    records = _resolve_path(raw, response_path)
    if not records:
        raise ValueError("Le tableau retourné est vide.")
    first = records[0]
    if not isinstance(first, dict):
        raise ValueError("Les enregistrements ne sont pas des objets JSON (dict attendu).")
    detected_cols = []
    for key in first.keys():
        sample = [str(r.get(key, "")) for r in records[:50] if r.get(key) is not None]
        detected_cols.append({"json_key": key, "name": key, "type": infer_column_type(sample, col_name=key).value})
    return records, detected_cols


@router.get("/create-from-webservice", response_class=HTMLResponse)
def create_from_webservice_page(request: Request, user: User = Depends(get_current_user)):
    return templates.TemplateResponse(
        request, "tables/create_from_webservice.html", {"auth_types": _WS_AUTH_TYPES},
    )


@router.post("/create-from-webservice/detect", response_class=HTMLResponse)
def detect_webservice(
    request: Request,
    user: User = Depends(get_current_user),
    url: str = Form(...),
    auth_type: str = Form("none"),
    auth_value: str = Form(""),
    auth_header: str = Form("X-API-Key"),
    response_path: str = Form(""),
):
    try:
        records, detected_cols = _ws_detect_fields(url, auth_type, auth_value, auth_header, response_path)
    except ValueError as e:
        return templates.TemplateResponse(
            request, "partials/webservice_detect_preview.html", {"error": str(e)},
        )
    return templates.TemplateResponse(
        request, "partials/webservice_detect_preview.html",
        {
            "detected_cols": detected_cols,
            "preview": records[:_WS_PREVIEW_ROWS],
            "total_records": len(records),
            "column_types": COLUMN_TYPES,
            "auth_types": _WS_AUTH_TYPES,
            "url": url, "auth_type": auth_type, "auth_value": auth_value,
            "auth_header": auth_header, "response_path": response_path,
        },
    )


@router.post("/create-from-webservice/confirm")
def confirm_webservice_table(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    table_name: str = Form(...),
    url: str = Form(...),
    auth_type: str = Form("none"),
    auth_value: str = Form(""),
    auth_header: str = Form("X-API-Key"),
    response_path: str = Form(""),
    sync_interval_minutes: int = Form(60),
    is_auto: str = Form(""),
    dedup_col_json_key: str = Form(""),
    col_json_keys: list[str] = Form(default=[]),
    col_names: list[str] = Form(default=[]),
    col_types: list[str] = Form(default=[]),
):
    try:
        records, _ = _ws_detect_fields(url, auth_type, auth_value, auth_header, response_path)
    except ValueError as e:
        return templates.TemplateResponse(
            request, "partials/webservice_detect_preview.html",
            {"error": f"Erreur lors de la récupération des données : {e}"},
        )
    final_cols = []
    for json_key, col_name, col_type_str in zip(col_json_keys, col_names, col_types):
        name = col_name.strip()
        if not name:
            continue
        try:
            ct = ColumnType(col_type_str)
        except ValueError:
            ct = ColumnType.TEXT
        final_cols.append({"json_key": json_key, "name": name, "type": ct})
    if not final_cols:
        return templates.TemplateResponse(
            request, "partials/webservice_detect_preview.html",
            {"error": "Aucune colonne sélectionnée."},
        )
    table = DataTable(name=table_name.strip() or "Table webservice", created_by_id=user.id)
    db.add(table)
    db.flush()
    db.add(TableOwner(table_id=table.id, user_id=user.id))
    col_objects = []
    for order, col_def in enumerate(final_cols):
        tc = TableColumn(table_id=table.id, name=col_def["name"], col_type=col_def["type"], order=order)
        db.add(tc)
        col_objects.append(tc)
    db.flush()
    field_mapping = {str(tc.id): col_def["json_key"] for tc, col_def in zip(col_objects, final_cols)}
    dedup_col_id = None
    if dedup_col_json_key:
        for tc, col_def in zip(col_objects, final_cols):
            if col_def["json_key"] == dedup_col_json_key:
                dedup_col_id = tc.id
                break
    for record in records[:MAX_ROWS]:
        if not isinstance(record, dict):
            continue
        row = TableRow(table_id=table.id, created_by_id=user.id)
        db.add(row)
        db.flush()
        for tc, col_def in zip(col_objects, final_cols):
            val = normalize_value(str(record.get(col_def["json_key"], "")), col_def["type"])
            db.add(CellValue(row_id=row.id, column_id=tc.id, value=val))
    import json as _json
    db.add(TableSync(
        table_id=table.id, url=url.strip(),
        auth_type=SyncAuthType(auth_type) if auth_type in _WS_AUTH_TYPES else SyncAuthType.NONE,
        auth_value=auth_value.strip(), auth_header=auth_header.strip() or "X-API-Key",
        response_path=response_path.strip(), field_mapping=_json.dumps(field_mapping),
        dedup_col_id=dedup_col_id, is_auto=bool(is_auto),
        sync_interval_minutes=max(1, sync_interval_minutes),
    ))
    log_action(db, user, "create_from_webservice", "table",
               resource_id=table.id, resource_name=table.name,
               details=f"{len(records[:MAX_ROWS])} ligne(s), {len(final_cols)} colonne(s) depuis {url}",
               table_id=table.id)
    db.commit()
    return RedirectResponse(url=f"/tables/{table.id}", status_code=303)


@router.get("/{table_id}", response_class=HTMLResponse)
def table_detail(
    request: Request,
    page: int = Query(1, ge=1),
    q: str = Query(""),
    tile: str = Query(""),
    page_size: int = Query(PAGE_SIZE),
    sort_col: str = Query(""),
    sort_dir: str = Query("asc"),
    table: DataTable = Depends(get_table_or_404),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if table.deleted_at is not None:
        raise HTTPException(status_code=404)
    if not can_access_table(table, user, db):
        raise HTTPException(status_code=403, detail="Accès refusé")
    from app.dependencies import get_visible_columns
    from app.models import TableRow

    visible_cols = get_visible_columns(table, user, db)
    visible_col_ids = {c.id for c in visible_cols}

    # Filtres par colonne depuis les query params (?col_123=val)
    col_filters = {k[7:]: v for k, v in request.query_params.items() if k.startswith("filter_") and v}

    tiles_col = get_tiles_column(db, table, user, visible_cols)
    base = filter_rows_query(db, table, visible_col_ids, q, col_filters, tiles_col, tile)

    page_size = page_size if page_size in ALLOWED_PAGE_SIZES else PAGE_SIZE
    total_count: int = base.count()
    total_pages = max(1, (total_count + page_size - 1) // page_size)
    page = min(max(1, page), total_pages)

    from app.routers.data import _apply_row_sort
    sort_col_id = int(sort_col) if sort_col.strip().isdigit() else None
    sort_col_obj = next((c for c in visible_cols if c.id == sort_col_id), None)
    sort_dir = "desc" if sort_dir == "desc" else "asc"
    rows = _apply_row_sort(
        base.options(subqueryload(TableRow.cell_values)), sort_col_obj, sort_dir
    ).limit(page_size).offset((page - 1) * page_size).all()

    rows_data = [
        {"row": row, "cells": {cv.column_id: cv.value for cv in row.cell_values if cv.column_id in visible_col_ids}}
        for row in rows
    ]

    trashed_rows = db.query(TableRow).options(
        subqueryload(TableRow.cell_values)
    ).filter(
        TableRow.table_id == table.id, TableRow.deleted_at != None
    ).order_by(TableRow.deleted_at.desc()).all()
    trashed_rows_data = [
        {"row": row, "cells": {cv.column_id: cv.value for cv in row.cell_values if cv.column_id in visible_col_ids}}
        for row in trashed_rows
    ]

    lat_col = next((c for c in visible_cols if c.col_type == ColumnType.LATITUDE), None)
    lon_col = next((c for c in visible_cols if c.col_type == ColumnType.LONGITUDE), None)
    date_cols = [c for c in visible_cols if c.col_type in (ColumnType.DATE, ColumnType.DATETIME)]

    is_owner = is_table_owner(table, user, db)
    can_write = can_access_table(table, user, db, require_write=True)

    from app.dependencies import is_column_readonly
    from app.alerts import get_alert_row_data
    from app.routers.data import _resolve_relation_labels
    from app.models import RowAttachment, RowComment
    from sqlalchemy import func as _func
    col_readonly = {col.id: is_column_readonly(col, user, db) for col in visible_cols}

    row_ids = [r.id for r in rows]
    comment_counts: dict[int, int] = {}
    attachment_counts: dict[int, int] = {}
    if row_ids:
        _counts = db.query(RowComment.row_id, _func.count(RowComment.id)).filter(
            RowComment.row_id.in_(row_ids)
        ).group_by(RowComment.row_id).all()
        comment_counts = dict(_counts)

        _att_counts = db.query(RowAttachment.row_id, _func.count(RowAttachment.id)).filter(
            RowAttachment.row_id.in_(row_ids)
        ).group_by(RowAttachment.row_id).all()
        attachment_counts = dict(_att_counts)

    table_sync = db.query(TableSync).filter_by(table_id=table.id).first()

    return templates.TemplateResponse(
        request, "tables/detail.html",
        {
            "user": user,
            "table": table,
            "columns": visible_cols,
            "rows_data": rows_data,
            "trashed_rows_data": trashed_rows_data,
            "is_owner": is_owner,
            "can_write": can_write,
            "col_readonly": col_readonly,
            "column_types": COLUMN_TYPES,
            "alerted_rows": get_alert_row_data(db, table.id, user.id),
            "relation_labels": _resolve_relation_labels(db, visible_cols),
            "page": page,
            "total_pages": total_pages,
            "total_count": total_count,
            "page_size": page_size,
            "allowed_page_sizes": ALLOWED_PAGE_SIZES,
            "q": q,
            "col_filters": col_filters,
            "tiles_col": tiles_col,
            "tile": tile if tiles_col else "",
            "sort_col": sort_col_obj.id if sort_col_obj else None,
            "sort_dir": sort_dir,
            "comment_counts": comment_counts,
            "attachment_counts": attachment_counts,
            "lat_col": lat_col,
            "lon_col": lon_col,
            "date_cols": date_cols,
            "table_sync": table_sync,
        },
    )


@router.get("/{table_id}/geojson")
def table_geojson(
    request: Request,
    q: str = Query(""),
    tile: str = Query(""),
    table: DataTable = Depends(get_table_or_404),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not can_access_table(table, user, db):
        raise HTTPException(status_code=403)

    from app.dependencies import get_visible_columns
    visible_cols = get_visible_columns(table, user, db)
    lat_col = next((c for c in visible_cols if c.col_type == ColumnType.LATITUDE), None)
    lon_col = next((c for c in visible_cols if c.col_type == ColumnType.LONGITUDE), None)

    if not lat_col or not lon_col:
        return {"type": "FeatureCollection", "features": []}

    visible_col_ids = {c.id for c in visible_cols}
    other_cols = [c for c in visible_cols if c.col_type not in (ColumnType.LATITUDE, ColumnType.LONGITUDE)]

    col_filters = {k[7:]: v for k, v in request.query_params.items() if k.startswith("filter_") and v}

    tiles_col = get_tiles_column(db, table, user, visible_cols)
    base = filter_rows_query(db, table, visible_col_ids, q, col_filters, tiles_col, tile)

    rows = base.options(subqueryload(TableRow.cell_values)).all()

    features = []
    for row in rows:
        cells = {cv.column_id: cv.value for cv in row.cell_values if cv.column_id in visible_col_ids}
        try:
            lat = float(cells.get(lat_col.id) or "")
            lon = float(cells.get(lon_col.id) or "")
        except ValueError:
            continue
        props = {"row_id": row.id}
        for col in other_cols:
            props[col.name] = cells.get(col.id, "")
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": props,
        })

    return {"type": "FeatureCollection", "features": features}


_EVENT_DATE_SLASH_RE = re.compile(r"^(\d{4})/(\d{2})/(\d{2})(.*)$")


def _normalize_event_date(value: str | None) -> str | None:
    """Tolère les valeurs de date mal formées rencontrées sur des imports anciens :
    chaîne littérale "None" (résidu d'import) et format YYYY/MM/DD au lieu de l'ISO
    YYYY-MM-DD attendu par FullCalendar. Retourne None si la valeur est inexploitable."""
    if not value or value.strip() == "" or value.strip() == "None":
        return None
    m = _EVENT_DATE_SLASH_RE.match(value.strip())
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}{m.group(4)}"
    return value


def _parse_event_dt(value: str):
    from datetime import datetime as _dt
    try:
        return _dt.fromisoformat(value.strip().replace(" ", "T", 1))
    except ValueError:
        return None


def _event_end(start: str, end_raw: str | None) -> str | None:
    """Date de fin d'un événement pour FullCalendar, ou None (événement d'un jour).
    La fin saisie est inclusive alors que FullCalendar attend une fin exclusive pour
    les journées entières : on ajoute un jour quand la fin est une date sans heure.
    Une fin illisible ou antérieure au début est ignorée."""
    from datetime import timedelta
    end = _normalize_event_date(end_raw)
    if not end:
        return None
    start_dt, end_dt = _parse_event_dt(start), _parse_event_dt(end)
    if start_dt is None or end_dt is None or end_dt < start_dt:
        return None
    if len(end.strip()) == 10:  # YYYY-MM-DD : journée entière
        return (end_dt + timedelta(days=1)).date().isoformat()
    return end


@router.get("/{table_id}/events")
def table_events(
    request: Request,
    q: str = Query(""),
    tile: str = Query(""),
    date_col: int = Query(...),
    end_col: str = Query(""),
    label_col: str = Query(""),
    table: DataTable = Depends(get_table_or_404),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not can_access_table(table, user, db):
        raise HTTPException(status_code=403)

    from app.dependencies import get_visible_columns
    visible_cols = get_visible_columns(table, user, db)
    visible_col_ids = {c.id for c in visible_cols}
    date_column = next(
        (c for c in visible_cols if c.id == date_col and c.col_type in (ColumnType.DATE, ColumnType.DATETIME)),
        None,
    )
    if not date_column:
        return []

    other_cols = [c for c in visible_cols if c.id != date_col]
    col_filters = {k[7:]: v for k, v in request.query_params.items() if k.startswith("filter_") and v}

    tiles_col = get_tiles_column(db, table, user, visible_cols)
    base = filter_rows_query(db, table, visible_col_ids, q, col_filters, tiles_col, tile)

    rows = base.options(subqueryload(TableRow.cell_values)).all()

    # Colonnes facultatives du bloc : ignorées si inconnues, masquées ou d'un type inadapté
    end_id = int(end_col) if end_col.strip().isdigit() else None
    if end_id is not None and not any(c.id == end_id and c.col_type in _CAL_DATE_TYPES for c in visible_cols):
        end_id = None
    label_id = int(label_col) if label_col.strip().isdigit() else None
    if label_id is not None and not any(c.id == label_id and c.col_type != ColumnType.RELATION for c in visible_cols):
        label_id = None

    events = []
    for row in rows:
        cells = {cv.column_id: cv.value for cv in row.cell_values if cv.column_id in visible_col_ids}
        start = _normalize_event_date(cells.get(date_col))
        if not start:
            continue
        if label_id is not None:
            label = cells.get(label_id)
            title = label if label and label != "None" else f"#{row.id}"
        else:
            title = next((cells[c.id] for c in other_cols if cells.get(c.id)), f"#{row.id}")
        event = {"id": row.id, "row_id": row.id, "title": title, "start": start}
        end = _event_end(start, cells.get(end_id)) if end_id is not None else None
        if end:
            event["end"] = end
        events.append(event)

    return events


# ── Calendrier : blocs d'affichage personnels ───────────────────────────────

_CAL_DATE_TYPES = (ColumnType.DATE, ColumnType.DATETIME)
CALENDAR_PALETTE = ["#2563eb", "#dc2626", "#9333ea", "#16a34a", "#ca8a04", "#ea580c", "#0891b2", "#db2777"]
CALENDAR_MAX_BLOCKS = 12


class CalendarBlockIn(BaseModel):
    """Champs modifiables d'un bloc. Seuls les champs envoyés sont pris en compte ;
    end_col_id / label_col_id à null = « aucune » (libellé automatique, événement d'un jour)."""
    date_col_id: int | None = None
    end_col_id: int | None = None
    label_col_id: int | None = None
    color: str | None = None
    visible: bool | None = None


def _calendar_access(table: DataTable, user: User, db: Session):
    """Vérifie l'accès en lecture et renvoie les colonnes visibles de l'utilisateur.
    Les blocs sont personnels : la lecture de la table suffit pour gérer les siens."""
    if table.deleted_at is not None:
        raise HTTPException(status_code=404)
    if not can_access_table(table, user, db):
        raise HTTPException(status_code=403)
    from app.dependencies import get_visible_columns
    return get_visible_columns(table, user, db)


def _serialize_calendar_block(block: CalendarBlock, cols_by_id: dict) -> dict | None:
    """Bloc tel que vu par l'utilisateur, ou None si sa colonne date n'est plus visible.
    Une date de fin ou un libellé devenus inaccessibles sont présentés comme « aucun »."""
    date_col = cols_by_id.get(block.date_col_id)
    if not date_col or date_col.col_type not in _CAL_DATE_TYPES:
        return None
    end_col = cols_by_id.get(block.end_col_id)
    label_col = cols_by_id.get(block.label_col_id)
    return {
        "id": block.id,
        "date_col_id": date_col.id,
        "date_col_name": date_col.name,
        "end_col_id": end_col.id if end_col and end_col.col_type in _CAL_DATE_TYPES else None,
        "label_col_id": label_col.id if label_col and label_col.col_type != ColumnType.RELATION else None,
        "color": block.color,
        "visible": block.visible,
    }


def _user_calendar_blocks(db: Session, table: DataTable, user: User) -> list[CalendarBlock]:
    return (
        db.query(CalendarBlock)
        .filter_by(user_id=user.id, table_id=table.id)
        .order_by(CalendarBlock.position, CalendarBlock.id)
        .all()
    )


def _apply_calendar_block_fields(block: CalendarBlock, data: CalendarBlockIn, cols_by_id: dict) -> None:
    """Valide puis applique les champs envoyés (400 si une colonne ou une couleur est invalide)."""
    sent = data.model_fields_set
    if "date_col_id" in sent:
        col = cols_by_id.get(data.date_col_id)
        if not col or col.col_type not in _CAL_DATE_TYPES:
            raise HTTPException(status_code=400, detail="Colonne date invalide.")
        block.date_col_id = col.id
    if "end_col_id" in sent:
        if data.end_col_id is None:
            block.end_col_id = None
        else:
            col = cols_by_id.get(data.end_col_id)
            if not col or col.col_type not in _CAL_DATE_TYPES:
                raise HTTPException(status_code=400, detail="Colonne date de fin invalide.")
            block.end_col_id = col.id
    if "label_col_id" in sent:
        if data.label_col_id is None:
            block.label_col_id = None
        else:
            col = cols_by_id.get(data.label_col_id)
            if not col or col.col_type == ColumnType.RELATION:
                raise HTTPException(status_code=400, detail="Colonne libellé invalide.")
            block.label_col_id = col.id
    if "color" in sent:
        color = (data.color or "").lower()
        if color not in CALENDAR_PALETTE:
            raise HTTPException(status_code=400, detail="Couleur invalide.")
        block.color = color
    if "visible" in sent and data.visible is not None:
        block.visible = data.visible


@router.get("/{table_id}/calendar-blocks")
def list_calendar_blocks(
    table: DataTable = Depends(get_table_or_404),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Blocs de l'utilisateur. S'il n'en a aucun, un bloc par défaut est créé sur la
    1re colonne date visible : le calendrier n'est jamais vide et reste modifiable."""
    visible_cols = _calendar_access(table, user, db)
    cols_by_id = {c.id: c for c in visible_cols}
    blocks = _user_calendar_blocks(db, table, user)
    if not blocks:
        first_date = next((c for c in visible_cols if c.col_type in _CAL_DATE_TYPES), None)
        if first_date:
            block = CalendarBlock(user_id=user.id, table_id=table.id, date_col_id=first_date.id,
                                  color=CALENDAR_PALETTE[0], position=0, visible=True)
            db.add(block)
            db.commit()
            blocks = [block]
    out = [b for b in (_serialize_calendar_block(b, cols_by_id) for b in blocks) if b]
    return {"blocks": out, "palette": CALENDAR_PALETTE, "max_blocks": CALENDAR_MAX_BLOCKS}


@router.post("/{table_id}/calendar-blocks")
def create_calendar_block(
    data: CalendarBlockIn = Body(default_factory=CalendarBlockIn),
    table: DataTable = Depends(get_table_or_404),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Nouveau bloc. Sans précision : 1re colonne date pas encore utilisée par un bloc
    (sinon la 1re), et 1re couleur de la palette pas encore prise."""
    visible_cols = _calendar_access(table, user, db)
    cols_by_id = {c.id: c for c in visible_cols}
    date_cols = [c for c in visible_cols if c.col_type in _CAL_DATE_TYPES]
    if not date_cols:
        raise HTTPException(status_code=400, detail="Cette table n'a aucune colonne date.")
    existing = _user_calendar_blocks(db, table, user)
    if len(existing) >= CALENDAR_MAX_BLOCKS:
        raise HTTPException(status_code=400, detail=f"Maximum {CALENDAR_MAX_BLOCKS} blocs.")

    used_cols = {b.date_col_id for b in existing}
    used_colors = {b.color for b in existing}
    block = CalendarBlock(
        user_id=user.id,
        table_id=table.id,
        date_col_id=next((c.id for c in date_cols if c.id not in used_cols), date_cols[0].id),
        color=next((c for c in CALENDAR_PALETTE if c not in used_colors),
                   CALENDAR_PALETTE[len(existing) % len(CALENDAR_PALETTE)]),
        position=max((b.position for b in existing), default=-1) + 1,
        visible=True,
    )
    _apply_calendar_block_fields(block, data, cols_by_id)
    db.add(block)
    db.commit()
    return _serialize_calendar_block(block, cols_by_id)


def _get_own_calendar_block(db: Session, table: DataTable, user: User, block_id: int) -> CalendarBlock:
    block = db.get(CalendarBlock, block_id)
    if not block or block.table_id != table.id or block.user_id != user.id:
        raise HTTPException(status_code=404, detail="Bloc introuvable.")
    return block


@router.patch("/{table_id}/calendar-blocks/{block_id}")
def update_calendar_block(
    block_id: int,
    data: CalendarBlockIn,
    table: DataTable = Depends(get_table_or_404),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    visible_cols = _calendar_access(table, user, db)
    cols_by_id = {c.id: c for c in visible_cols}
    block = _get_own_calendar_block(db, table, user, block_id)
    _apply_calendar_block_fields(block, data, cols_by_id)
    db.commit()
    out = _serialize_calendar_block(block, cols_by_id)
    if out is None:
        raise HTTPException(status_code=404, detail="Bloc introuvable.")
    return out


@router.delete("/{table_id}/calendar-blocks/{block_id}")
def delete_calendar_block(
    block_id: int,
    table: DataTable = Depends(get_table_or_404),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _calendar_access(table, user, db)
    block = _get_own_calendar_block(db, table, user, block_id)
    db.delete(block)
    db.commit()
    return {"ok": True}


# ── Vignettes : filtre rapide par valeur exacte d'une colonne ───────────────

TILES_MAX = 50
_BOOL_LABELS = {"true": "Oui", "1": "Oui", "True": "Oui", "false": "Non", "0": "Non", "False": "Non"}


class TilesColumnIn(BaseModel):
    col_id: int | None = None


def _tiles_access(table: DataTable, user: User, db: Session):
    if table.deleted_at is not None:
        raise HTTPException(status_code=404)
    if not can_access_table(table, user, db):
        raise HTTPException(status_code=403)
    from app.dependencies import get_visible_columns
    return get_visible_columns(table, user, db)


@router.get("/{table_id}/tiles")
def table_tiles(
    request: Request,
    q: str = Query(""),
    table: DataTable = Depends(get_table_or_404),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Nombre de lignes par valeur de la colonne des vignettes de l'utilisateur, selon la
    recherche et les filtres en cours (la vignette sélectionnée n'est pas appliquée :
    chaque nombre correspond à ce qu'on obtiendra en cliquant sur la vignette)."""
    visible_cols = _tiles_access(table, user, db)
    tiles_col = get_tiles_column(db, table, user, visible_cols)
    if tiles_col is None:
        return {"column": None, "total": 0, "items": [], "more": 0}

    visible_col_ids = {c.id for c in visible_cols}
    col_filters = {k[7:]: v for k, v in request.query_params.items() if k.startswith("filter_") and v}
    base = filter_rows_query(db, table, visible_col_ids, q, col_filters)
    total = base.count()

    row_ids = base.with_entities(TableRow.id)
    counts = dict(
        db.query(CellValue.value, sa_func.count(sa_func.distinct(CellValue.row_id)))
        .filter(
            CellValue.column_id == tiles_col.id,
            CellValue.row_id.in_(row_ids),
            CellValue.value.notin_(EMPTY_VALUES),
        )
        .group_by(CellValue.value)
        .all()
    )
    # Lignes sans valeur (pas de cellule, cellule vide ou « None ») : vignette « (vide) »
    empty = total - sum(counts.values())

    def _label(value: str) -> str:
        if tiles_col.col_type == ColumnType.BOOLEAN:
            return _BOOL_LABELS.get(value, value)
        return value

    items = []
    if tiles_col.col_type == ColumnType.SELECT and tiles_col.select_options:
        # Ordre des options du « select », y compris celles sans ligne (utile pour des statuts)
        for opt in (o.strip() for o in tiles_col.select_options.split(",")):
            if opt and not any(it["value"] == opt for it in items):
                items.append({"value": opt, "label": opt, "count": counts.pop(opt, 0)})
    items += sorted(
        ({"value": v, "label": _label(v), "count": n} for v, n in counts.items()),
        key=lambda it: (-it["count"], it["label"].lower()),
    )

    more = max(0, len(items) - TILES_MAX)
    items = items[:TILES_MAX]
    if empty > 0:
        items.append({"value": TILE_EMPTY, "label": "(vide)", "count": empty})
    return {
        "column": {"id": tiles_col.id, "name": tiles_col.name},
        "total": total,
        "items": items,
        "more": more,
    }


@router.get("/{table_id}/tiles/columns")
def table_tiles_columns(
    table: DataTable = Depends(get_table_or_404),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Colonnes proposées pour les vignettes, avec leur nombre de valeurs différentes :
    « select » et oui/non d'abord, puis les autres par nombre de valeurs croissant."""
    visible_cols = _tiles_access(table, user, db)
    candidates = [c for c in visible_cols if c.col_type != ColumnType.RELATION]
    distinct = dict(
        db.query(CellValue.column_id, sa_func.count(sa_func.distinct(CellValue.value)))
        .join(TableRow, TableRow.id == CellValue.row_id)
        .filter(
            TableRow.table_id == table.id,
            TableRow.deleted_at == None,  # noqa: E711
            CellValue.column_id.in_([c.id for c in candidates]),
            CellValue.value.notin_(EMPTY_VALUES),
        )
        .group_by(CellValue.column_id)
        .all()
    ) if candidates else {}
    preferred = (ColumnType.SELECT, ColumnType.BOOLEAN)
    out = [
        {
            "id": c.id,
            "name": c.name,
            "type": c.col_type.value,
            "distinct": distinct.get(c.id, 0),
            "suitable": c.col_type in preferred or distinct.get(c.id, 0) <= TILES_MAX,
        }
        for c in candidates
    ]
    out.sort(key=lambda c: (not c["suitable"], c["type"] not in ("select", "boolean"), c["distinct"]))
    current = get_tiles_column(db, table, user, visible_cols)
    return {"columns": out, "current": current.id if current else None, "max": TILES_MAX}


@router.put("/{table_id}/tiles/column")
def set_tiles_column(
    data: TilesColumnIn,
    table: DataTable = Depends(get_table_or_404),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Choisit (ou retire, col_id = null) la colonne des vignettes de l'utilisateur."""
    visible_cols = _tiles_access(table, user, db)
    if data.col_id is not None and not any(
        c.id == data.col_id and c.col_type != ColumnType.RELATION for c in visible_cols
    ):
        raise HTTPException(status_code=400, detail="Colonne invalide pour les vignettes.")
    pref = db.query(UserTablePref).filter_by(user_id=user.id, table_id=table.id).first()
    if pref is None:
        pref = UserTablePref(user_id=user.id, table_id=table.id)
        db.add(pref)
    pref.tiles_col_id = data.col_id
    db.commit()
    return {"col_id": data.col_id}


@router.get("/{table_id}/edit", response_class=HTMLResponse)
def edit_table_page(
    request: Request,
    table: DataTable = Depends(get_table_or_404),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if table.deleted_at is not None:
        raise HTTPException(status_code=404)
    if not is_table_owner(table, user, db) and not user.is_admin:
        raise HTTPException(status_code=403, detail="Accès refusé")
    return templates.TemplateResponse(
        request, "tables/edit.html",
        {
            "user": user,
            "table": table,
            "column_types": COLUMN_TYPES,
            "all_tables_json": _all_tables_json(db, user, exclude_id=table.id),
        },
    )


@router.post("/{table_id}/edit")
def edit_table(
    request: Request,
    table_id: int,
    name: str = Form(...),
    description: str = Form(""),
    col_ids: list[str] = Form(default=[]),
    col_names: list[str] = Form(default=[]),
    col_types: list[str] = Form(default=[]),
    col_required: list[str] = Form(default=[]),
    col_unique: list[str] = Form(default=[]),
    col_personal_data: list[str] = Form(default=[]),
    col_options: list[str] = Form(default=[]),
    col_descriptions: list[str] = Form(default=[]),
    col_related_table_ids: list[str] = Form(default=[]),
    col_related_display_col_ids: list[str] = Form(default=[]),
    col_related_value_col_ids: list[str] = Form(default=[]),
    rgpd_finalite: str = Form(""),
    rgpd_base_legale: str = Form(""),
    rgpd_duree_conservation: str = Form(""),
    rgpd_responsable: str = Form(""),
    rgpd_destinataires: str = Form(""),
    rgpd_hors_ue: str = Form(""),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    table = db.get(DataTable, table_id)
    if not table:
        raise HTTPException(status_code=404)
    if not is_table_owner(table, user, db) and not user.is_admin:
        raise HTTPException(status_code=403)

    # ── Capture de l'état avant modification ──────────────────────────────
    old_name = table.name
    old_description = table.description or ""
    old_cols = {
        col.id: {"name": col.name, "type": col.col_type.value, "description": col.description or ""}
        for col in table.columns
    }

    # ── Pré-validation : doublons sur les colonnes nouvellement marquées unique ──
    unique_set = set(col_unique)
    existing_ids = {str(c.id) for c in table.columns}
    dup_errors: dict[int, dict] = {}
    for i, cid in enumerate(col_ids):
        if cid and cid in existing_ids and str(i) in unique_set:
            col_obj = db.get(TableColumn, int(cid))
            if col_obj and not col_obj.is_unique:
                dupes = (
                    db.query(CellValue.value)
                    .join(TableRow, CellValue.row_id == TableRow.id)
                    .filter(
                        CellValue.column_id == int(cid),
                        TableRow.deleted_at.is_(None),
                        CellValue.value != "",
                    )
                    .group_by(sa_func.lower(CellValue.value))
                    .having(sa_func.count(CellValue.id) > 1)
                    .all()
                )
                if dupes:
                    col_name = col_names[i].strip() if i < len(col_names) else col_obj.name
                    dup_errors[int(cid)] = {
                        "col_name": col_name,
                        "values": [r[0] for r in dupes],
                    }
    if dup_errors:
        return templates.TemplateResponse(
            request, "tables/edit.html",
            {
                "user": user,
                "table": table,
                "column_types": COLUMN_TYPES,
                "all_tables_json": _all_tables_json(db, user, exclude_id=table.id),
                "dup_errors": dup_errors,
            },
        )

    table.name = name
    table.description = description
    table.rgpd_finalite = rgpd_finalite
    table.rgpd_base_legale = rgpd_base_legale
    table.rgpd_duree_conservation = rgpd_duree_conservation
    table.rgpd_responsable = rgpd_responsable
    table.rgpd_destinataires = rgpd_destinataires
    table.rgpd_hors_ue = bool(rgpd_hors_ue)

    submitted_ids = set(col_ids)

    # Delete removed columns
    for col in list(table.columns):
        if str(col.id) not in submitted_ids:
            db.delete(col)

    required_set = set(col_required)
    personal_data_set = set(col_personal_data)
    # Formulaire sans aucun champ description (client antérieur, appel direct) :
    # ne pas effacer les descriptions existantes
    descriptions_submitted = bool(col_descriptions)
    for i, (cid, cname, ctype) in enumerate(zip(col_ids, col_names, col_types)):  # noqa: B007
        cname = cname.strip()
        if not cname:
            continue
        options = col_options[i] if i < len(col_options) else ""
        # Champ texte toujours soumis (même replié) : l'index reste aligné sur col_names
        col_description = clean_column_description(col_descriptions[i] if i < len(col_descriptions) else "")
        rel_table_id = None
        rel_display_col_id = None
        rel_value_col_id = None
        if ctype == "relation":
            try:
                rel_table_id = int(col_related_table_ids[i]) if i < len(col_related_table_ids) and col_related_table_ids[i] else None
                rel_display_col_id = int(col_related_display_col_ids[i]) if i < len(col_related_display_col_ids) and col_related_display_col_ids[i] else None
                rel_value_col_id = int(col_related_value_col_ids[i]) if i < len(col_related_value_col_ids) and col_related_value_col_ids[i] else None
            except (ValueError, IndexError):
                pass
        if cid and cid in existing_ids:
            col = db.get(TableColumn, int(cid))
            if col:
                col.name = cname
                col.col_type = ColumnType(ctype)
                col.order = i
                col.required = (str(i) in required_set)
                col.is_unique = (str(i) in unique_set)
                col.is_personal_data = (str(i) in personal_data_set)
                col.select_options = options
                if descriptions_submitted:
                    col.description = col_description
                col.related_table_id = rel_table_id
                col.related_display_col_id = rel_display_col_id
                col.related_value_col_id = rel_value_col_id
        else:
            col = TableColumn(
                table_id=table.id,
                name=cname,
                col_type=ColumnType(ctype),
                order=i,
                required=(str(i) in required_set),
                is_unique=(str(i) in unique_set),
                is_personal_data=(str(i) in personal_data_set),
                select_options=options,
                description=col_description,
                related_table_id=rel_table_id,
                related_display_col_id=rel_display_col_id,
                related_value_col_id=rel_value_col_id,
            )
            db.add(col)

    # ── Construction du diff avant/après ──────────────────────────────────
    diff = []
    if old_name != name:
        diff.append(f'Nom : "{old_name}" → "{name}"')
    if old_description != (description or ""):
        diff.append(f'Description : "{old_description}" → "{description or ""}"')
    for col_id, old in old_cols.items():
        if str(col_id) not in submitted_ids:
            diff.append(f'Colonne supprimée : "{old["name"]}" ({old["type"]})')
    for i, (cid, cname, ctype) in enumerate(zip(col_ids, col_names, col_types)):
        cname = cname.strip()
        if not cname:
            continue
        if cid and cid in existing_ids:
            old = old_cols.get(int(cid))
            if old:
                if old["name"] != cname:
                    diff.append(f'Colonne : "{old["name"]}" → "{cname}"')
                if old["type"] != ctype:
                    diff.append(f'Type "{cname}" : {old["type"]} → {ctype}')
                new_desc = clean_column_description(col_descriptions[i] if i < len(col_descriptions) else "")
                if descriptions_submitted and old["description"] != new_desc:
                    diff.append(f'Description "{cname}" : "{old["description"]}" → "{new_desc}"')
        else:
            diff.append(f'Colonne ajoutée : "{cname}" ({ctype})')

    log_action(db, user, "edit_table", "table",
               resource_id=table.id, resource_name=name, table_id=table.id,
               details="\n".join(diff) if diff else "Aucune modification")
    db.commit()
    return RedirectResponse(url=f"/tables/{table_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/{table_id}/delete")
def trash_table(
    table_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from datetime import datetime
    table = db.get(DataTable, table_id)
    if not table:
        raise HTTPException(status_code=404)
    if not is_table_owner(table, user, db) and not user.is_admin:
        raise HTTPException(status_code=403)
    table.deleted_at = datetime.utcnow()
    log_action(db, user, "trash_table", "table",
               resource_id=table.id, resource_name=table.name, table_id=table.id)
    db.commit()
    return RedirectResponse(url="/tables/", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/{table_id}/restore")
def restore_table(
    table_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    table = db.get(DataTable, table_id)
    if not table:
        raise HTTPException(status_code=404)
    if not is_table_owner(table, user, db) and not user.is_admin:
        raise HTTPException(status_code=403)
    table.deleted_at = None
    log_action(db, user, "restore_table", "table",
               resource_id=table.id, resource_name=table.name, table_id=table.id)
    db.commit()
    return RedirectResponse(url="/tables/", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/{table_id}/delete-permanent")
def delete_table_permanent(
    table_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    table = db.get(DataTable, table_id)
    if not table:
        raise HTTPException(status_code=404)
    if not is_table_owner(table, user, db) and not user.is_admin:
        raise HTTPException(status_code=403)
    if table.deleted_at is None:
        raise HTTPException(status_code=400, detail="La table doit d'abord être mise à la corbeille")
    log_action(db, user, "delete_table", "table",
               resource_id=table.id, resource_name=table.name, table_id=table.id)

    # Suppression en masse via SQL pour éviter N DELETE ORM sur les cellules et lignes.
    # Les IDs sont matérialisés en Python pour éviter les sous-requêtes temporaires SQLite
    # qui causent des erreurs I/O sur filesystem Windows/WSL.
    row_ids = [r[0] for r in db.execute(select(TableRow.id).where(TableRow.table_id == table.id)).fetchall()]
    if row_ids:
        _CHUNK = 500
        for i in range(0, len(row_ids), _CHUNK):
            db.execute(sa_delete(CellValue).where(CellValue.row_id.in_(row_ids[i:i + _CHUNK])))
    db.execute(sa_delete(TableRow).where(TableRow.table_id == table.id))

    # SQLite peut réutiliser l'id libéré par ce DELETE pour une prochaine table créée
    # (pas de mot-clé AUTOINCREMENT sur data_tables). Détacher les logs de cette table
    # évite qu'ils se retrouvent affichés sous une future table qui récupérerait le même id.
    db.execute(sa_update(ActivityLog).where(ActivityLog.table_id == table.id).values(table_id=None))

    # Même raison : des blocs calendrier orphelins seraient repris par une future table de même id.
    db.execute(sa_delete(CalendarBlock).where(CalendarBlock.table_id == table.id))
    db.execute(sa_delete(UserTablePref).where(UserTablePref.table_id == table.id))

    # Contrairement aux logs, une alerte n'a pas vocation à survivre à sa table : on la
    # supprime (objet par objet pour que le cascade ORM sur AlertState/AlertRecipient
    # s'applique). Les notifications déjà émises survivent, alert_id nullifié comme lors
    # d'une suppression d'alerte individuelle (voir delete_alert dans routers/alerts.py).
    for alert in db.query(Alert).filter(Alert.table_id == table.id).all():
        db.query(AlertNotification).filter_by(alert_id=alert.id).update(
            {AlertNotification.alert_id: None}
        )
        db.delete(alert)

    db.delete(table)  # supprime colonnes, permissions, owners via cascade ORM (peu nombreux)
    db.commit()
    return RedirectResponse(url="/tables/", status_code=status.HTTP_303_SEE_OTHER)
