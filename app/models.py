import enum
from datetime import datetime
from sqlalchemy import (
    Boolean, DateTime, Enum, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base


class SyncAuthType(str, enum.Enum):
    NONE = "none"
    BEARER = "bearer"
    API_KEY = "api_key"
    BASIC = "basic"


class SyncMode(str, enum.Enum):
    OVERWRITE = "overwrite"       # supprime tout, réinsère
    UPSERT = "upsert"             # met à jour + insère + supprime absents (dedup requis)
    APPEND_NO_DUP = "append_no_dup"  # insère uniquement si clé absente (dedup requis)
    APPEND_DUP = "append_dup"    # insère toujours tout


class AlertScope(str, enum.Enum):
    PRIVATE = "private"
    GLOBAL = "global"
    CUSTOM = "custom"


class ColumnType(str, enum.Enum):
    TEXT = "text"
    INTEGER = "integer"
    FLOAT = "float"
    DATE = "date"
    DATETIME = "datetime"
    BOOLEAN = "boolean"
    EMAIL = "email"
    SELECT = "select"
    RELATION = "relation"
    LATITUDE = "latitude"
    LONGITUDE = "longitude"


class PermissionLevel(str, enum.Enum):
    READ = "read"
    WRITE = "write"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(256), nullable=False)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    is_email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    tables: Mapped[list["DataTable"]] = relationship(back_populates="owner")
    owned_tables: Mapped[list["TableOwner"]] = relationship(back_populates="user")
    table_permissions: Mapped[list["TablePermission"]] = relationship(back_populates="user")
    column_permissions: Mapped[list["ColumnPermission"]] = relationship(back_populates="user")
    rows: Mapped[list["TableRow"]] = relationship(back_populates="created_by")
    row_comments: Mapped[list["RowComment"]] = relationship(back_populates="author")
    row_attachments: Mapped[list["RowAttachment"]] = relationship(back_populates="uploader")


class DataTable(Base):
    __tablename__ = "data_tables"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=None)
    dpo_declared: Mapped[bool] = mapped_column(Boolean, default=False)
    rgpd_finalite: Mapped[str] = mapped_column(Text, default="")
    rgpd_base_legale: Mapped[str] = mapped_column(String(64), default="")
    rgpd_duree_conservation: Mapped[str] = mapped_column(String(128), default="")
    rgpd_responsable: Mapped[str] = mapped_column(String(256), default="")
    rgpd_destinataires: Mapped[str] = mapped_column(Text, default="")
    rgpd_hors_ue: Mapped[bool] = mapped_column(Boolean, default=False)

    owner: Mapped["User"] = relationship(back_populates="tables")
    columns: Mapped[list["TableColumn"]] = relationship(
        back_populates="table", cascade="all, delete-orphan", order_by="TableColumn.order"
    )
    rows: Mapped[list["TableRow"]] = relationship(
        back_populates="table", cascade="all, delete-orphan"
    )
    permissions: Mapped[list["TablePermission"]] = relationship(
        back_populates="table", cascade="all, delete-orphan"
    )
    co_owners: Mapped[list["TableOwner"]] = relationship(
        back_populates="table", cascade="all, delete-orphan"
    )


COLUMN_DESCRIPTION_MAX_LENGTH = 250


def clean_column_description(value: str | None) -> str:
    """Normalise une description de colonne : une seule ligne, espaces compactés, tronquée."""
    return " ".join((value or "").split())[:COLUMN_DESCRIPTION_MAX_LENGTH]


class TableColumn(Base):
    __tablename__ = "table_columns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    table_id: Mapped[int] = mapped_column(ForeignKey("data_tables.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    col_type: Mapped[ColumnType] = mapped_column(Enum(ColumnType), default=ColumnType.TEXT)
    order: Mapped[int] = mapped_column(Integer, default=0)
    required: Mapped[bool] = mapped_column(Boolean, default=False)
    is_unique: Mapped[bool] = mapped_column(Boolean, default=False)
    is_personal_data: Mapped[bool] = mapped_column(Boolean, default=False)
    select_options: Mapped[str] = mapped_column(Text, default="")  # comma-separated
    # Aide affichée à la saisie (texte brut, une ligne, COLUMN_DESCRIPTION_MAX_LENGTH max)
    description: Mapped[str] = mapped_column(Text, default="")
    # Colonnes relation (type RELATION uniquement) — pas de FK pour survivre aux suppressions
    related_table_id: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    related_display_col_id: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    # Colonne dont la valeur est stockée dans la cellule (si None → stocke l'ID de ligne)
    related_value_col_id: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)

    table: Mapped["DataTable"] = relationship(back_populates="columns")
    cell_values: Mapped[list["CellValue"]] = relationship(
        back_populates="column", cascade="all, delete-orphan"
    )
    column_permissions: Mapped[list["ColumnPermission"]] = relationship(
        back_populates="column", cascade="all, delete-orphan"
    )


class TableRow(Base):
    __tablename__ = "table_rows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    table_id: Mapped[int] = mapped_column(ForeignKey("data_tables.id"), nullable=False)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=None)

    table: Mapped["DataTable"] = relationship(back_populates="rows")
    created_by: Mapped["User"] = relationship(back_populates="rows")
    cell_values: Mapped[list["CellValue"]] = relationship(
        back_populates="row", cascade="all, delete-orphan"
    )
    comments: Mapped[list["RowComment"]] = relationship(
        back_populates="row", cascade="all, delete-orphan",
        order_by="RowComment.created_at",
    )
    attachments: Mapped[list["RowAttachment"]] = relationship(
        back_populates="row", cascade="all, delete-orphan",
        order_by="RowAttachment.uploaded_at",
    )


class CellValue(Base):
    __tablename__ = "cell_values"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    row_id: Mapped[int] = mapped_column(ForeignKey("table_rows.id"), nullable=False)
    column_id: Mapped[int] = mapped_column(ForeignKey("table_columns.id"), nullable=False)
    value: Mapped[str] = mapped_column(Text, default="")

    row: Mapped["TableRow"] = relationship(back_populates="cell_values")
    column: Mapped["TableColumn"] = relationship(back_populates="cell_values")


class TablePermission(Base):
    __tablename__ = "table_permissions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    table_id: Mapped[int] = mapped_column(ForeignKey("data_tables.id"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    level: Mapped[PermissionLevel] = mapped_column(
        Enum(PermissionLevel), default=PermissionLevel.READ
    )

    table: Mapped["DataTable"] = relationship(back_populates="permissions")
    user: Mapped["User"] = relationship(back_populates="table_permissions")


class ColumnPermission(Base):
    __tablename__ = "column_permissions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    column_id: Mapped[int] = mapped_column(ForeignKey("table_columns.id"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    readonly: Mapped[bool] = mapped_column(Boolean, default=False)

    column: Mapped["TableColumn"] = relationship(back_populates="column_permissions")
    user: Mapped["User"] = relationship(back_populates="column_permissions")


class TableOwner(Base):
    __tablename__ = "table_owners"
    __table_args__ = (UniqueConstraint("table_id", "user_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    table_id: Mapped[int] = mapped_column(ForeignKey("data_tables.id"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)

    table: Mapped["DataTable"] = relationship(back_populates="co_owners")
    user: Mapped["User"] = relationship(back_populates="owned_tables")


class TableFavorite(Base):
    __tablename__ = "table_favorites"
    __table_args__ = (UniqueConstraint("user_id", "table_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    table_id: Mapped[int] = mapped_column(ForeignKey("data_tables.id"), nullable=False)


class UserTablePref(Base):
    """Préférences d'affichage d'un utilisateur sur une table (une ligne par couple).
    tiles_col_id : colonne dont les valeurs sont affichées en vignettes de filtre rapide.
    Pas de FK sur la colonne : une colonne supprimée ou masquée est simplement ignorée."""
    __tablename__ = "user_table_prefs"
    __table_args__ = (UniqueConstraint("user_id", "table_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    table_id: Mapped[int] = mapped_column(ForeignKey("data_tables.id"), nullable=False)
    tiles_col_id: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)


class CalendarBlock(Base):
    """Bloc d'affichage personnel de la vue Calendrier : une série d'événements
    (colonne date de début, date de fin facultative, libellé, couleur) propre à un
    utilisateur sur une table. Les colonnes ne sont pas des FK : un bloc dont une
    colonne a disparu ou est masquée pour l'utilisateur est simplement ignoré à l'affichage."""
    __tablename__ = "calendar_blocks"
    __table_args__ = (Index("ix_calendar_blocks_user_table", "user_id", "table_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    table_id: Mapped[int] = mapped_column(ForeignKey("data_tables.id"), nullable=False)
    date_col_id: Mapped[int] = mapped_column(Integer, nullable=False)
    end_col_id: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    label_col_id: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    color: Mapped[str] = mapped_column(String(7), nullable=False, default="#2563eb")
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    visible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Alert(Base):
    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    table_id: Mapped[int] = mapped_column(Integer, nullable=False)  # pas de FK — survit à suppression table
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    scope: Mapped[AlertScope] = mapped_column(Enum(AlertScope), default=AlertScope.PRIVATE)
    conditions: Mapped[str] = mapped_column(Text, default="[]")   # JSON
    actions: Mapped[str] = mapped_column(Text, default="{}")      # JSON
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    created_by: Mapped["User"] = relationship()
    states: Mapped[list["AlertState"]] = relationship(back_populates="alert", cascade="all, delete-orphan")
    recipients: Mapped[list["AlertRecipient"]] = relationship(back_populates="alert", cascade="all, delete-orphan")


class AlertRecipient(Base):
    """Destinataires explicites d'une alerte de portée CUSTOM."""
    __tablename__ = "alert_recipients"
    __table_args__ = (UniqueConstraint("alert_id", "user_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    alert_id: Mapped[int] = mapped_column(ForeignKey("alerts.id"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)

    alert: Mapped["Alert"] = relationship(back_populates="recipients")
    user: Mapped["User"] = relationship()


class AlertState(Base):
    __tablename__ = "alert_states"
    __table_args__ = (UniqueConstraint("alert_id", "row_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    alert_id: Mapped[int] = mapped_column(ForeignKey("alerts.id"), nullable=False)
    row_id: Mapped[int] = mapped_column(Integer, nullable=False)  # pas de FK — survit à suppression ligne
    is_triggered: Mapped[bool] = mapped_column(Boolean, default=False)
    last_triggered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    alert: Mapped["Alert"] = relationship(back_populates="states")


class AlertNotification(Base):
    __tablename__ = "alert_notifications"
    __table_args__ = (
        Index("ix_alert_notifications_user_id", "user_id"),
        Index("ix_alert_notifications_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    alert_id: Mapped[int | None] = mapped_column(Integer, nullable=True)   # pas de FK — survit à suppression alerte
    alert_name: Mapped[str] = mapped_column(String(128), default="")       # dénormalisé
    row_id: Mapped[int | None] = mapped_column(Integer, nullable=True)     # pas de FK
    table_id: Mapped[int | None] = mapped_column(Integer, nullable=True)   # pas de FK
    table_name: Mapped[str] = mapped_column(String(128), default="")       # dénormalisé
    message: Mapped[str] = mapped_column(Text, default="")
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    user: Mapped["User"] = relationship()


class ActivityLog(Base):
    __tablename__ = "activity_logs"
    __table_args__ = (
        Index("ix_activity_logs_timestamp", "timestamp"),
        Index("ix_activity_logs_resource_type", "resource_type"),
        # Pas de FK sur table_id : l'historique survit à la suppression de la table
        Index("ix_activity_logs_table_id", "table_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    # username est dénormalisé : reste lisible même si l'utilisateur est supprimé
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False)
    resource_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    resource_name: Mapped[str] = mapped_column(String(256), default="")
    details: Mapped[str] = mapped_column(Text, default="")
    # table_id sans FK — permet de filtrer par table sans cascade sur suppression
    table_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class TableSync(Base):
    __tablename__ = "table_syncs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    table_id: Mapped[int] = mapped_column(ForeignKey("data_tables.id"), nullable=False, unique=True)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    auth_type: Mapped[SyncAuthType] = mapped_column(Enum(SyncAuthType), default=SyncAuthType.NONE)
    auth_value: Mapped[str] = mapped_column(Text, default="")   # token / "user:pass" / api key value
    auth_header: Mapped[str] = mapped_column(String(128), default="X-API-Key")  # pour auth_type=api_key
    response_path: Mapped[str] = mapped_column(String(256), default="")         # "data", "results.items", etc.
    field_mapping: Mapped[str] = mapped_column(Text, default="{}")              # JSON {"col_id": "json_key"}
    dedup_col_id: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    sync_mode: Mapped[SyncMode] = mapped_column(String(32), default=SyncMode.OVERWRITE)
    is_auto: Mapped[bool] = mapped_column(Boolean, default=False)
    sync_interval_minutes: Mapped[int] = mapped_column(Integer, default=60)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=None)
    last_sync_status: Mapped[str] = mapped_column(String(16), default="")       # "ok" | "error" | ""
    last_sync_message: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    table: Mapped["DataTable"] = relationship()


class PasswordResetToken(Base):
    __tablename__ = "password_reset_tokens"
    __table_args__ = (Index("ix_password_reset_tokens_token", "token"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=None)

    user: Mapped["User"] = relationship()


class RowComment(Base):
    __tablename__ = "row_comments"
    __table_args__ = (
        Index("ix_row_comments_row_id", "row_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    row_id: Mapped[int] = mapped_column(ForeignKey("table_rows.id"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    edited_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=None)

    row: Mapped["TableRow"] = relationship(back_populates="comments")
    author: Mapped["User"] = relationship(back_populates="row_comments")


class RowAttachment(Base):
    __tablename__ = "row_attachments"
    __table_args__ = (Index("ix_row_attachments_row_id", "row_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    row_id: Mapped[int] = mapped_column(ForeignKey("table_rows.id"), nullable=False)
    table_id: Mapped[int] = mapped_column(ForeignKey("data_tables.id"), nullable=False)
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    row: Mapped["TableRow"] = relationship(back_populates="attachments")
    uploader: Mapped["User"] = relationship(back_populates="row_attachments")

