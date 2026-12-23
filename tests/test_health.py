from sqlalchemy import event


def test_health_is_public_and_json(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_health_does_not_touch_the_database(client, engine):
    queries = []
    event.listen(engine, "before_cursor_execute", lambda *a, **k: queries.append(a[2]))
    assert client.get("/health").status_code == 200
    assert queries == []


def test_health_supports_head(client):
    assert client.head("/health").status_code == 200
