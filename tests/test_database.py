import threading
import time

import pytest
from sqlalchemy import text
from sqlalchemy.pool import QueuePool

import app.database as database

sqlcipher3 = pytest.importorskip("sqlcipher3")


@pytest.fixture
def encrypted_engine(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "_ENCRYPTION_KEY", "cle-de-test")
    monkeypatch.setattr(database, "DATABASE_URL", f"sqlite:///{tmp_path / 'chiffree.db'}")
    engine = database._make_engine()
    yield engine
    engine.dispose()


def test_encrypted_engine_uses_queue_pool(encrypted_engine):
    # SingletonThreadPool (choix par défaut de SQLAlchemy pour l'URL "sqlite://") ferme les
    # connexions des autres threads au-delà de 5 : segfault dans sqlcipher3.
    assert isinstance(encrypted_engine.pool, QueuePool)


def test_encrypted_engine_survives_many_threads(encrypted_engine):
    """Plus de threads que de connexions gardées, comme le pool de threads de FastAPI."""
    with encrypted_engine.begin() as conn:
        conn.execute(text("CREATE TABLE t (v INTEGER)"))
        conn.execute(text("INSERT INTO t VALUES (1), (2), (3)"))

    errors = []

    def work():
        end = time.time() + 1.5
        while time.time() < end:
            try:
                with encrypted_engine.connect() as conn:
                    assert conn.execute(text("SELECT count(*) FROM t")).scalar() == 3
            except Exception as exc:  # pragma: no cover - remonté par l'assertion finale
                errors.append(repr(exc))

    threads = [threading.Thread(target=work) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
