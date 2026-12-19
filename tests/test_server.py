from fastapi.testclient import TestClient

from app.server import create_app


def _app(demo_db, dev=True):
    async def refresher():
        from fixtures.cedar_house import current_raw

        return current_raw()

    return create_app(db=demo_db, dev=dev, refresher=refresher, enable_scheduler=False)


def test_pages_and_relative_assets(demo_db):
    client = TestClient(_app(demo_db))
    page = client.get("/")
    assert page.status_code == 200
    assert 'href="static/app.css"' in page.text
    assert 'src="static/app.js"' in page.text
    assert 'href="/static/app.css"' not in page.text
    assert "onclick=" not in page.text
    assert " style=" not in page.text
    assert "x-frame-options" not in {key.lower() for key in page.headers}
    css = client.get("/static/app.css")
    assert css.status_code == 200
    health = client.get("/api/health")
    assert health.json()["dev"] is True
    missing = client.get("/api/node", params={"id": "entity:does.not_exist"})
    assert missing.status_code == 404


def test_ingress_prefix_is_applied_once(demo_db):
    client = TestClient(_app(demo_db))
    both = client.get(
        "/",
        headers={
            "X-Forwarded-Prefix": "/api/hassio_ingress/abc",
            "X-Ingress-Path": "/api/hassio_ingress/abc",
        },
    )
    assert 'href="/api/hassio_ingress/abc/"' in both.text
    assert both.text.count("/api/hassio_ingress/abc") == 1
    rejected = client.get("/", headers={"X-Forwarded-Prefix": "https://evil.example/phish"})
    assert "evil.example" not in rejected.text


def test_production_mode_only_accepts_the_supervisor(demo_db):
    client = TestClient(_app(demo_db, dev=False))
    assert client.get("/api/health").status_code == 403
    allowed = TestClient(_app(demo_db, dev=False), client=("172.30.32.2", 40000))
    assert allowed.get("/api/health").status_code == 200


def test_refresh_and_inventory_edit(demo_db):
    client = TestClient(_app(demo_db))
    before = client.get("/api/changes").json()
    refreshed = client.post("/api/refresh")
    assert refreshed.status_code == 200
    assert client.get("/api/node", params={"id": "device:dev_hue_bridge"}).status_code == 200
    saved = client.put(
        "/api/inventory",
        json={
            "node_id": "device:dev_hue_bridge",
            "purchase_date": "2024-05-01",
            "store": "Northwind Electric",
            "order_number": "NW-1",
            "price": "59.99",
            "warranty_end": "2027-05-01",
            "notes": "Updated from the UI",
        },
    )
    assert saved.status_code == 200
    again = client.get("/api/node", params={"id": "device:dev_hue_bridge"}).json()
    assert again["manual"]["notes"] == "Updated from the UI"
    assert before["changes"]
    rejected = client.put(
        "/api/inventory",
        json={"node_id": "entity:light.kitchen_main", "notes": "nope"},
    )
    assert rejected.status_code == 404


def test_loops_api_lists_cedar_house_cycles(demo_db):
    client = TestClient(_app(demo_db))
    report = client.get("/api/loops")
    assert report.status_code == 200
    body = report.json()
    assert body["counts"]["total"] >= 3
    first = body["loops"][0]
    detail = client.get("/api/loop", params={"id": first["id"]})
    assert detail.status_code == 200
    assert detail.json()["chain"]
    missing = client.get("/api/loop", params={"id": "loop:missing"})
    assert missing.status_code == 404
    page = client.get("/")
    assert 'href="#/loops"' in page.text
