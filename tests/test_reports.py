"""Print / Save as PDF impact reports over the Cedar House demo."""

from fastapi.testclient import TestClient

from app import __version__
from app.physical import physical_id_for
from app.queries import loops
from app.reports import display_name, impact_report, loop_report, loops_report
from app.server import create_app


def _app(demo_db, dev=True):
    async def refresher():
        from fixtures.cedar_house import current_raw

        return current_raw()

    return create_app(db=demo_db, dev=dev, refresher=refresher, enable_scheduler=False)


def _section(report, heading):
    return next(section for section in report["sections"] if section["heading"] == heading)


def test_display_name_keeps_the_parent_beside_a_generic_entity():
    assert display_name({"name": "Battery", "device_name": "Living room TV"}) == "Battery · Living room TV"
    assert display_name({"name": "Living room TV", "device_name": "Living room TV"}) == "Living room TV"
    assert display_name({"name": "Battery", "physical_name": "Living room TV", "device_name": "Living room TV"}) == (
        "Battery · Living room TV"
    )


def test_physical_device_report_puts_hardware_at_the_top(demo_db):
    with demo_db._lock:
        physical_id = physical_id_for(demo_db._conn, "device:dev_tv_local")
        report = impact_report(demo_db._conn, physical_id)
    assert report["kind"] == "impact"
    assert report["physical"]["name"] == "Living room TV"
    assert report["physical"]["area"]
    assert report["physical"]["manufacturer"] == "ExampleCast"
    assert report["physical"]["model"] == "EC-55"
    member_names = {item["name"] for item in report["physical"]["members"]}
    assert "Living room TV" in member_names
    assert "Living Room Television" in member_names
    assert report["purchase"]["store"] == "Example Parts Co"
    assert report["generated_at"]
    assert report["snapshot_at"]
    lost = _section(report, "Goes offline with it")
    labels = {item["display_name"] for item in lost["items"]}
    assert "Battery · Living room TV" in labels
    assert all(item["checkbox"] for item in lost["items"])
    assert report["checkbox"] == "☐"


def test_ha_member_and_generic_entity_keep_the_physical_parent(demo_db):
    with demo_db._lock:
        from_member = impact_report(demo_db._conn, "device:dev_tv_homekit")
        battery = impact_report(demo_db._conn, "entity:sensor.living_room_tv_battery")
    assert from_member["physical"]["name"] == "Living room TV"
    assert from_member["target"]["node_id"] == "device:dev_tv_homekit"
    assert battery["physical"]["name"] == "Living room TV"
    assert battery["target"]["display_name"] == "Battery · Living room TV"
    assert battery["purchase"]["order_number"] == "EP-5700"


def test_ungrouped_device_report_includes_purchase_and_blast_radius(demo_db):
    with demo_db._lock:
        report = impact_report(demo_db._conn, "device:dev_hue_bridge")
    assert report["physical"] is None
    assert report["target"]["name"] == "Hue Bridge"
    assert report["target"]["manufacturer"] == "Signify"
    assert report["purchase"]["store"] == "Northwind Electric"
    lost_ids = {item["node_id"] for item in _section(report, "Goes offline with it")["items"]}
    assert "entity:light.kitchen_main" in lost_ids
    kitchen = next(item for item in _section(report, "Goes offline with it")["items"] if item["node_id"] == "entity:light.kitchen_main")
    assert kitchen["kind_label"] == "Entity"
    battery = next(
        (
            item
            for item in _section(report, "Goes offline with it")["items"]
            if item["name"] == "Battery"
        ),
        None,
    )
    if battery:
        assert " · " in battery["display_name"]
    chain_ids = {item["node_id"] for item in _section(report, "Further along the chain")["items"]}
    assert "entity:automation.goodnight" in chain_ids


def test_automation_report_lists_triggers_steps_and_downstream_impact(demo_db):
    with demo_db._lock:
        report = impact_report(demo_db._conn, "entity:automation.goodnight")
    assert report["subject"]["kind"] == "automation"
    headings = {group["heading"] for group in report["subject"]["groups"]}
    assert "Scripts called" in headings or "Actions" in headings
    scripts = []
    for group in report["subject"]["groups"]:
        scripts.extend(item["node_id"] for item in group["items"])
    assert "entity:script.goodnight" in scripts or "entity:script.announce" in scripts
    assert report["summary"]
    assert any(section["items"] or section["heading"] for section in report["sections"])


def test_script_report_includes_involved_references(demo_db):
    with demo_db._lock:
        report = impact_report(demo_db._conn, "entity:script.evening_lights")
    assert report["subject"]["kind"] == "script"
    ids = {item["node_id"] for group in report["subject"]["groups"] for item in group["items"]}
    assert "entity:light.kitchen_main" in ids or "entity:light.living_main" in ids


def test_loop_report_includes_chain_guards_and_severity(demo_db):
    with demo_db._lock:
        listing = loops(demo_db._conn)
        loop_id = listing["loops"][0]["id"]
        report = loop_report(demo_db._conn, loop_id)
        overview = loops_report(demo_db._conn)
    assert report["kind"] == "loop"
    assert report["severity"]
    assert report["severity_label"]
    chain = _section(report, "Chain")
    assert chain["items"]
    assert all("☐" not in (item.get("display_name") or "") for item in chain["items"])
    guards = _section(report, "Guards")
    assert guards["items"]
    referenced = _section(report, "Referenced entities and devices")
    assert referenced["items"]
    assert overview["kind"] == "loops"
    assert overview["counts"]["total"] >= 3
    assert all(item["checkbox"] for item in _section(overview, "Detected loops")["items"])


def test_missing_reports_are_absent(demo_db):
    with demo_db._lock:
        assert impact_report(demo_db._conn, "entity:does.not_exist") is None
        assert loop_report(demo_db._conn, "loop:missing") is None


def test_print_pages_are_ink_friendly_checklists(demo_db):
    client = TestClient(_app(demo_db))
    with demo_db._lock:
        physical_id = physical_id_for(demo_db._conn, "device:dev_tv_local")
        loop_id = loops(demo_db._conn)["loops"][0]["id"]
    physical = client.get("/print/impact", params={"id": physical_id})
    assert physical.status_code == 200
    html = physical.text
    assert "Domino" in html
    assert "Print / Save as PDF" in html
    assert "☐" in html
    assert "Notes" in html
    assert "Handwritten notes while you work" not in html
    assert 'class="notes-box"' in html
    assert "Physical device" in html
    assert "Living room TV" in html
    assert "Battery · Living room TV" in html
    assert "Generated" in html
    assert "Map snapshot" in html
    assert "Cedar House demo" in html
    assert 'href="static/print.css"' in html
    assert '<base href="/">' in html
    assert 'src="static/print.js"' in html
    assert "class=\"topbar\"" not in html
    assert "onclick=" not in html
    assert " style=" not in html
    automation = client.get("/print/impact", params={"id": "entity:automation.goodnight"})
    assert automation.status_code == 200
    assert "Goodnight" in automation.text
    assert "What Goodnight uses" in automation.text
    loop = client.get("/print/loop", params={"id": loop_id})
    assert loop.status_code == 200
    assert "Circular trigger loop" in loop.text
    assert "Guards" in loop.text
    overview = client.get("/print/loops")
    assert overview.status_code == 200
    assert "Detected loops" in overview.text
    missing = client.get("/print/impact", params={"id": "entity:missing"})
    assert missing.status_code == 404
    css = client.get("/static/print.css")
    assert css.status_code == 200
    assert "@media print" in css.text
    assert "break-inside: avoid" in css.text
    js = client.get("/static/app.js")
    assert "Print / Save as PDF" in js.text
    assert "print/impact" in js.text


def test_print_footer_markup_and_page_margin_boxes(demo_db):
    client = TestClient(_app(demo_db))
    with demo_db._lock:
        physical_id = physical_id_for(demo_db._conn, "device:dev_tv_local")
        loop_id = loops(demo_db._conn)["loops"][0]["id"]
    pages = [
        client.get("/print/impact", params={"id": physical_id}),
        client.get("/print/impact", params={"id": "entity:automation.goodnight"}),
        client.get("/print/loop", params={"id": loop_id}),
        client.get("/print/loops"),
        client.get("/print/impact", params={"id": "entity:missing"}),
    ]
    version_label = f"Domino v{__version__}"
    for page in pages:
        assert page.status_code in {200, 404}
        html = page.text
        assert 'class="print-footer-source"' in html
        assert 'class="print-footer-generated"' in html
        assert 'class="print-footer-version"' in html
        assert version_label in html
        assert "print/footer.css?generated=" in html
        assert "onclick=" not in html
        assert " style=" not in html
        generated = html.split('class="print-footer-generated">', 1)[1].split("<", 1)[0]
        assert generated
        assert "UTC" in generated
        footer = client.get("/print/footer.css", params={"generated": generated})
        assert footer.status_code == 200
        assert "text/css" in footer.headers["content-type"]
        assert f'@bottom-left {{ content: "{generated}"; }}' in footer.text
        assert f'@bottom-center {{ content: "{version_label}"; }}' in footer.text
    css = client.get("/static/print.css").text
    assert "@bottom-left" in css
    assert "@bottom-center" in css
    assert "@bottom-right" in css
    assert 'content: "Page " counter(page) " of " counter(pages)' in css
    assert "margin: 14mm 12mm 22mm 12mm" in css
    assert version_label == "Domino v1.0.0"
    rejected = client.get("/print/footer.css", params={"generated": '"; } body { color: red'})
    assert rejected.status_code == 200
    assert "color: red" not in rejected.text


def test_print_pages_keep_the_ingress_prefix(demo_db):
    client = TestClient(_app(demo_db))
    page = client.get(
        "/print/impact",
        params={"id": "device:dev_hue_bridge"},
        headers={
            "X-Forwarded-Prefix": "/api/hassio_ingress/abc",
            "X-Ingress-Path": "/api/hassio_ingress/abc",
        },
    )
    assert page.status_code == 200
    assert 'href="/api/hassio_ingress/abc/"' in page.text
    assert page.text.count("/api/hassio_ingress/abc") == 1
    assert 'href="static/print.css"' in page.text
    standalone = client.get("/print/impact", params={"id": "device:dev_hue_bridge"})
    assert '<base href="/">' in standalone.text
    css = client.get("/static/print.css")
    assert css.status_code == 200
    rejected = client.get("/print/loops", headers={"X-Forwarded-Prefix": "https://evil.example/phish"})
    assert "evil.example" not in rejected.text


def test_report_api_and_share_mode(demo_db):
    client = TestClient(_app(demo_db))
    report = client.get("/api/report/impact", params={"id": "device:dev_hue_bridge"})
    assert report.status_code == 200
    body = report.json()
    assert body["title"] == "What breaks if this goes away"
    assert body["generated_at"]
    missing = client.get("/api/report/loop", params={"id": "loop:missing"})
    assert missing.status_code == 404
    client.put("/api/settings", json={"privacy_mode": True})
    masked = client.get("/print/impact", params={"id": "device:dev_hue_bridge"})
    assert masked.status_code == 200
    assert "Share mode is on" in masked.text
    api = client.get("/api/report/impact", params={"id": "device:dev_tv_local"})
    assert api.status_code == 200
    assert api.json()["physical"]["name"] == "Living room TV"
