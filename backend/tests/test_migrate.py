import sqlite3

from sqlalchemy import create_engine

from app.db import migrate


def _database(path, revision: str):
    with sqlite3.connect(path) as conn:
        conn.execute("create table alembic_version (version_num varchar(32))")
        conn.execute("insert into alembic_version values (?)", (revision,))
        conn.execute("create table marker (id integer)")


def test_database_from_a_newer_finora_opens_without_migrating(tmp_path, monkeypatch):
    """Antes: "Can't locate revision identified by ..." e o programa não abria."""
    path = tmp_path / "managerfinance.db"
    _database(path, "ffffffffffff")
    engine = create_engine(f"sqlite:///{path}")
    monkeypatch.setattr(migrate, "engine", engine)

    assert migrate.newer_than_app() is True
    migrate.upgrade()  # não levanta

    with sqlite3.connect(path) as conn:
        assert conn.execute("select version_num from alembic_version").fetchone() == (
            "ffffffffffff",
        )
        assert conn.execute("select count(*) from marker").fetchone() == (0,)
    assert not (tmp_path / "managerfinance.db.bak").exists()
    engine.dispose()


def test_known_revision_is_not_newer(tmp_path, monkeypatch):
    path = tmp_path / "managerfinance.db"
    _database(path, "f1a2b3c4d5e6")
    engine = create_engine(f"sqlite:///{path}")
    monkeypatch.setattr(migrate, "engine", engine)
    assert migrate.newer_than_app() is False
    engine.dispose()
