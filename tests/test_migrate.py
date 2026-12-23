import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text

from app import migrate, models  # noqa: F401
from app.db import Base


@pytest.fixture()
def fresh():
    eng = create_engine("sqlite://")
    yield eng
    eng.dispose()


def _tables(eng):
    return set(inspect(eng).get_table_names())


def test_fresh_database_is_built_by_migrations(fresh):
    migrate.upgrade(fresh)
    assert {"users", "products", "sales", "alembic_version"} <= _tables(fresh)


def test_migrated_schema_matches_the_models(fresh):
    migrate.upgrade(fresh)
    with fresh.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


def test_legacy_database_is_stamped_and_keeps_its_data(fresh):
    Base.metadata.create_all(fresh)  # what the app did before Alembic
    with fresh.begin() as conn:
        conn.execute(text("INSERT INTO products (marca, prenda, precio_lista, published, created_at) VALUES ('Nike','Remera',1,1,'2026-01-01')"))
    migrate.upgrade(fresh)
    with fresh.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM products")).scalar() == 1
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0001"


def test_upgrade_is_idempotent(fresh):
    migrate.upgrade(fresh)
    migrate.upgrade(fresh)
    with fresh.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM alembic_version")).scalar() == 1
