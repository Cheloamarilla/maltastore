from fastapi.testclient import TestClient

from app import create_app
from app.routers import public


class FakeResp:
    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


ROW = {
    "Marca": "Nike", "Prenda": "Remera", "Color": "Negro", "Talle": "M",
    "Ventas": "0", "Precio de Lista": "100000", "Imagen": "",
}


def test_home_and_inventario_still_work(monkeypatch):
    monkeypatch.setattr(public.requests, "get", lambda *a, **k: FakeResp([ROW]))
    client = TestClient(create_app())
    r = client.get("/")
    assert r.status_code == 200
    assert "Nike" in r.text
    r = client.get("/inventario")
    assert r.status_code == 200
    assert r.json() == {"inventario": [ROW]}
