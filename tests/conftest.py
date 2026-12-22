import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app import models


@pytest.fixture()
def engine():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def db(engine):
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as session:
        yield session


@pytest.fixture()
def user(db):
    u = models.User(username="ana", password_hash="x", role="vendedor", active=True)
    db.add(u)
    db.commit()
    return u


@pytest.fixture()
def product(db):
    p = models.Product(marca="Nike", prenda="Remera", precio_lista=100000)
    db.add(p)
    db.commit()
    return p
