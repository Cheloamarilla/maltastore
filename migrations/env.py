"""Alembic environment. The database comes from the app (DATABASE_URL), or from an already open
connection passed by app.migrate (so tests and the app share one engine)."""
from alembic import context

from app import models  # noqa: F401  (register tables on Base.metadata)
from app.db import Base, engine

target_metadata = Base.metadata


def _run(connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata,
                      compare_type=True, render_as_batch=connection.dialect.name == "sqlite")
    with context.begin_transaction():
        context.run_migrations()


connection = context.config.attributes.get("connection")
if connection is not None:
    _run(connection)
else:
    with engine.connect() as conn:
        _run(conn)
