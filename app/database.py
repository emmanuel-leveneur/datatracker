from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import QueuePool

from app.config import settings

DATABASE_URL = settings.DATABASE_URL
_ENCRYPTION_KEY = settings.DB_ENCRYPTION_KEY


def _make_engine():
    if _ENCRYPTION_KEY and DATABASE_URL.startswith("sqlite:///"):
        import sqlcipher3

        db_path = DATABASE_URL[len("sqlite:///"):]

        def _creator():
            conn = sqlcipher3.connect(db_path, check_same_thread=False)
            safe_key = _ENCRYPTION_KEY.replace('"', '""')
            conn.execute(f'PRAGMA key="{safe_key}"')
            return conn

        # poolclass explicite : avec l'URL "sqlite://" (base en mémoire), SQLAlchemy choisirait
        # SingletonThreadPool, qui ferme les connexions des autres threads au-delà de 5 threads,
        # même en cours d'utilisation → segfault dans sqlcipher3 sous le pool de threads FastAPI.
        # QueuePool prête chaque connexion à un seul thread à la fois. Ouvrir une connexion
        # chiffrée coûte ~0,2 s (dérivation de clé du PRAGMA key) : on en garde 20 ouvertes,
        # assez pour les requêtes simultanées courantes, sans les recréer à chaque pic.
        return create_engine("sqlite://", creator=_creator, poolclass=QueuePool,
                             pool_size=20, max_overflow=20)

    connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
    return create_engine(DATABASE_URL, connect_args=connect_args)


engine = _make_engine()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def create_tables():
    from app import models  # noqa: F401
    Base.metadata.create_all(bind=engine)
    _run_migrations()


def _run_migrations():
    """Migrations incrémentales pour les colonnes ajoutées après la création initiale."""
    # table_name → list of (column_name, ALTER statement)
    migrations_by_table = {
        "activity_logs": [
            ("table_id", "ALTER TABLE activity_logs ADD COLUMN table_id INTEGER"),
        ],
        "data_tables": [
            ("deleted_at", "ALTER TABLE data_tables ADD COLUMN deleted_at DATETIME"),
            ("dpo_declared", "ALTER TABLE data_tables ADD COLUMN dpo_declared BOOLEAN DEFAULT 0"),
            ("rgpd_finalite", "ALTER TABLE data_tables ADD COLUMN rgpd_finalite TEXT DEFAULT ''"),
            ("rgpd_base_legale", "ALTER TABLE data_tables ADD COLUMN rgpd_base_legale VARCHAR(64) DEFAULT ''"),
            ("rgpd_duree_conservation", "ALTER TABLE data_tables ADD COLUMN rgpd_duree_conservation VARCHAR(128) DEFAULT ''"),
            ("rgpd_responsable", "ALTER TABLE data_tables ADD COLUMN rgpd_responsable VARCHAR(256) DEFAULT ''"),
            ("rgpd_destinataires", "ALTER TABLE data_tables ADD COLUMN rgpd_destinataires TEXT DEFAULT ''"),
            ("rgpd_hors_ue", "ALTER TABLE data_tables ADD COLUMN rgpd_hors_ue BOOLEAN DEFAULT 0"),
        ],
        "table_rows": [
            ("deleted_at", "ALTER TABLE table_rows ADD COLUMN deleted_at DATETIME"),
        ],
        "alerts": [
            ("actions", "ALTER TABLE alerts ADD COLUMN actions TEXT DEFAULT '{}'"),
        ],
        "table_columns": [
            ("related_table_id", "ALTER TABLE table_columns ADD COLUMN related_table_id INTEGER"),
            ("related_display_col_id", "ALTER TABLE table_columns ADD COLUMN related_display_col_id INTEGER"),
            ("related_value_col_id", "ALTER TABLE table_columns ADD COLUMN related_value_col_id INTEGER"),
            ("is_unique", "ALTER TABLE table_columns ADD COLUMN is_unique BOOLEAN DEFAULT 0"),
            ("is_personal_data", "ALTER TABLE table_columns ADD COLUMN is_personal_data BOOLEAN DEFAULT 0"),
            ("description", "ALTER TABLE table_columns ADD COLUMN description TEXT DEFAULT ''"),
        ],
        "users": [
            ("is_email_verified", "ALTER TABLE users ADD COLUMN is_email_verified BOOLEAN DEFAULT 0"),
        ],
        "table_syncs": [
            ("sync_mode", "ALTER TABLE table_syncs ADD COLUMN sync_mode VARCHAR DEFAULT 'overwrite'"),
        ],
    }
    with engine.connect() as conn:
        for table_name, columns in migrations_by_table.items():
            existing = {
                row[1]
                for row in conn.execute(text(f"PRAGMA table_info({table_name})"))
            }
            for col_name, stmt in columns:
                if col_name not in existing:
                    conn.execute(text(stmt))
                    conn.commit()

        # Seeding : opérations conditionnelles sur les tables existantes
        tables_in_db = {
            row[0]
            for row in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))
        }

        # Valider automatiquement les comptes existants avant l'introduction de la vérification email
        if "users" in tables_in_db:
            conn.execute(text("UPDATE users SET is_email_verified = 1 WHERE is_email_verified = 0"))
            conn.commit()

        # S'assurer que chaque créateur de table est aussi dans table_owners
        if "table_owners" in tables_in_db:
            conn.execute(text(
                "INSERT OR IGNORE INTO table_owners (table_id, user_id) "
                "SELECT id, created_by_id FROM data_tables WHERE created_by_id IS NOT NULL"
            ))
            conn.commit()
