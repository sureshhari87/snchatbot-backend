"""Draft races only in a new password-protected loopback PostgreSQL cluster."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event

import catalogue_drafts
from models import AppConfigEntry
from tests.test_catalogue_drafts import SKU, row
from tests.test_webhook_inbox_postgres import inbox_postgres as inbox_postgres


def service(factory):
    engine = factory.kw["bind"]
    assert engine.url.host == "127.0.0.1" and engine.url.username == "inbox_test"
    AppConfigEntry.__table__.create(engine)
    application = FastAPI()

    def get_db():
        with factory() as db:
            yield db

    def permission(name):
        assert name == "products:manage"
        return lambda: SimpleNamespace(id="synthetic-admin")

    catalogue_drafts.install(application, get_db, permission, lambda *args: None)
    return application


def race_after_two_reads(engine, action):
    barrier, lock = Barrier(2), Lock()
    counter = 0

    def synchronize(connection, cursor, statement, parameters, context, executemany):
        nonlocal counter
        if not statement.lstrip().upper().startswith("SELECT"):
            return
        if "app_config_entries" not in statement or "WHERE" not in statement.upper():
            return
        with lock:
            wait = counter < 2
            if wait:
                counter += 1
        if wait:
            barrier.wait(timeout=20)

    event.listen(engine, "after_cursor_execute", synchronize)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(action, value) for value in ("2", "3")]
            results = [future.result(timeout=35) for future in futures]
        assert counter == 2
        return results
    finally:
        event.remove(engine, "after_cursor_execute", synchronize)


def test_concurrent_stale_edits_commit_exactly_one_version(inbox_postgres):
    factory = inbox_postgres
    application = service(factory)
    with TestClient(application) as client:
        imported = client.post(
            "/admin/catalogue/drafts/import",
            json={"source_sha256": "a" * 64, "rows": [row()]},
        )
        assert imported.status_code == 200
        revision = client.get("/admin/catalogue/drafts/" + SKU).json()["revision"]

    def edit(value):
        with TestClient(application) as client:
            return client.patch(
                "/admin/catalogue/drafts/" + SKU,
                json={"revision": revision, "source_values": {"stock": value}},
            ).status_code

    assert sorted(race_after_two_reads(factory.kw["bind"], edit)) == [200, 409]
    with factory() as db:
        records = db.query(AppConfigEntry).all()
        assert len(records) == 1 and records[0].is_public is False
        result = catalogue_drafts.output(records[0])
        assert result["edit_sequence"] == 1
        assert result["revision"] != revision
        assert result["source_values"]["stock"] in {"2", "3"}
        assert result["source_values"]["metalWeight"] == ""


def test_concurrent_import_has_one_record_and_safe_idempotent_retry(inbox_postgres):
    factory = inbox_postgres
    application = service(factory)
    payload = {"source_sha256": "a" * 64, "rows": [row()]}

    def upload(_):
        with TestClient(application) as client:
            return client.post("/admin/catalogue/drafts/import", json=payload).status_code

    assert sorted(race_after_two_reads(factory.kw["bind"], upload)) == [200, 409]
    with TestClient(application) as client:
        response = client.post("/admin/catalogue/drafts/import", json=payload)
    assert response.status_code == 200
    assert response.json() == {"created": [], "unchanged": [SKU], "published_count": 0}
    with factory() as db:
        records = db.query(AppConfigEntry).all()
        assert len(records) == 1 and records[0].is_public is False
        assert catalogue_drafts.output(records[0])["source_values"] == row()
