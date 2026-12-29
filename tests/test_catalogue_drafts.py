"""Private draft contracts using synthetic rows and the full application wiring."""

from copy import deepcopy

import pytest
from sqlalchemy import select

import main
from database import Base
from models import AppConfigEntry

PREFIX = "catalogue.preparation."
SKU = "STAGE-TEST-0001"


def row(sku=SKU, **values):
    return {
        "sku": sku,
        "name": "Synthetic preparation ring",
        "stock": "",
        "metalWeight": "",
        "makingCharge": "",
        "diamondCharge": "",
        "purity": "Silver999",
        "wastagePercent": "18",
        **values,
    }


def upload(client, headers, rows):
    return client.post(
        "/admin/catalogue/drafts/import",
        headers=headers,
        json={"source_sha256": "a" * 64, "rows": rows},
    )


def saved(client, headers, sku=SKU):
    response = client.get("/admin/catalogue/drafts/" + sku, headers=headers)
    assert response.status_code == 200
    return response.json()


def non_draft_snapshot(db):
    db.expire_all()
    return deepcopy(
        {
            table.name: [
                tuple(result)
                for result in db.execute(select(table).order_by(*table.primary_key.columns))
            ]
            for table in Base.metadata.sorted_tables
            if table.name != AppConfigEntry.__tablename__
        }
    )


ROUTES = [
    ("GET", "/admin/catalogue/drafts", None),
    ("GET", "/admin/catalogue/drafts/" + SKU, None),
    (
        "POST",
        "/admin/catalogue/drafts/import",
        {"source_sha256": "a" * 64, "rows": [row()]},
    ),
    (
        "PATCH",
        "/admin/catalogue/drafts/" + SKU,
        {"revision": "a" * 64, "source_values": {"stock": "1"}},
    ),
]


@pytest.mark.parametrize("method,path,body", ROUTES)
def test_draft_routes_require_auth_and_reject_customers(client, auth_headers, method, path, body):
    assert client.request(method, path, json=body).status_code == 401
    assert client.request(method, path, json=body, headers=auth_headers).status_code == 403


@pytest.mark.parametrize("method,path,body", ROUTES)
def test_config_permission_alone_does_not_grant_product_drafts(
    client, admin_headers, monkeypatch, method, path, body
):
    monkeypatch.setattr(main, "user_permissions", lambda user: {"config:manage"})
    assert client.request(method, path, json=body, headers=admin_headers).status_code == 403


def test_preparation_preserves_source_text_and_changes_no_other_tables(client, admin_headers, db):
    baseline = non_draft_snapshot(db)
    response = upload(client, admin_headers, [row()])
    assert response.status_code == 200
    assert response.json() == {"created": [SKU], "unchanged": [], "published_count": 0}
    before = saved(client, admin_headers)
    assert before["source_values"] == row()
    assert before["state"] == "preparation"
    assert before["published"] is False and before["purchase_enabled"] is False
    response = client.patch(
        "/admin/catalogue/drafts/" + SKU,
        headers=admin_headers,
        json={"revision": before["revision"], "source_values": {"stock": "5"}},
    )
    assert response.status_code == 200
    assert response.json()["source_values"] == row(stock="5")
    assert response.json()["edit_sequence"] == 1
    assert response.json()["revision"] != before["revision"]
    entry = db.query(AppConfigEntry).filter_by(key=PREFIX + SKU).one()
    assert entry.is_public is False
    assert non_draft_snapshot(db) == baseline


def test_list_and_detail_are_not_cacheable(client, admin_headers):
    assert upload(client, admin_headers, [row()]).status_code == 200
    for path in ("/admin/catalogue/drafts", "/admin/catalogue/drafts/" + SKU):
        response = client.get(path, headers=admin_headers)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"


def test_stale_revision_cannot_overwrite_an_owner_edit(client, admin_headers):
    assert upload(client, admin_headers, [row()]).status_code == 200
    revision = saved(client, admin_headers)["revision"]
    path = "/admin/catalogue/drafts/" + SKU
    first = client.patch(
        path,
        headers=admin_headers,
        json={"revision": revision, "source_values": {"stock": "4"}},
    )
    assert first.status_code == 200
    stale = client.patch(
        path,
        headers=admin_headers,
        json={"revision": revision, "source_values": {"stock": "99"}},
    )
    assert stale.status_code == 409
    assert saved(client, admin_headers)["source_values"] == row(stock="4")


def test_retry_import_keeps_owner_edits_without_duplicate_records(client, admin_headers, db):
    assert upload(client, admin_headers, [row()]).status_code == 200
    original = saved(client, admin_headers)
    assert (
        client.patch(
            "/admin/catalogue/drafts/" + SKU,
            headers=admin_headers,
            json={"revision": original["revision"], "source_values": {"stock": "5"}},
        ).status_code
        == 200
    )
    retried = upload(client, admin_headers, [row()])
    assert retried.status_code == 200
    assert retried.json() == {"created": [], "unchanged": [SKU], "published_count": 0}
    assert saved(client, admin_headers)["source_values"]["stock"] == "5"
    assert db.query(AppConfigEntry).filter_by(key=PREFIX + SKU).count() == 1


def test_changed_duplicate_rolls_back_the_entire_import_batch(client, admin_headers, db):
    assert upload(client, admin_headers, [row()]).status_code == 200
    response = upload(
        client, admin_headers, [row("STAGE-NEW-0002"), row(name="Changed source name")]
    )
    assert response.status_code == 409
    assert db.query(AppConfigEntry).filter_by(key=PREFIX + "STAGE-NEW-0002").count() == 0
    assert saved(client, admin_headers)["source_values"] == row()


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [row()] * 51,
        [row(), row()],
        [row(stock=1)],
        [row(active="true")],
        [row(name="")],
        [row(description="x" * 8001)],
        [row(description="bad\x00text")],
        [row(sku="bad/path")],
    ],
)
def test_invalid_batches_do_not_create_records(client, admin_headers, db, rows):
    assert upload(client, admin_headers, rows).status_code == 422
    assert db.query(AppConfigEntry).filter(AppConfigEntry.key.startswith(PREFIX)).count() == 0


@pytest.mark.parametrize("source_hash", [None, "", "a" * 63, "A" * 64, 123])
def test_invalid_source_hash_is_rejected(client, admin_headers, source_hash):
    response = client.post(
        "/admin/catalogue/drafts/import",
        headers=admin_headers,
        json={"source_sha256": source_hash, "rows": [row()]},
    )
    assert response.status_code == 422


def test_pagination_uses_stable_sku_order_without_gaps(client, admin_headers):
    assert (
        upload(
            client,
            admin_headers,
            [row("STAGE-0003"), row("STAGE-0001"), row("STAGE-0002")],
        ).status_code
        == 200
    )
    first = client.get("/admin/catalogue/drafts", headers=admin_headers, params={"limit": 2})
    assert first.status_code == 200
    assert [item["sku"] for item in first.json()["drafts"]] == ["STAGE-0001", "STAGE-0002"]
    second = client.get(
        "/admin/catalogue/drafts",
        headers=admin_headers,
        params={"limit": 2, "after": first.json()["next"]},
    )
    assert second.status_code == 200
    assert [item["sku"] for item in second.json()["drafts"]] == ["STAGE-0003"]
    assert second.json()["next"] is None


@pytest.mark.parametrize("parameters", [{"limit": 0}, {"limit": 201}, {"after": "../invalid"}])
def test_invalid_pagination_is_rejected(client, admin_headers, parameters):
    assert (
        client.get("/admin/catalogue/drafts", headers=admin_headers, params=parameters).status_code
        == 422
    )


def test_draft_sku_cannot_be_changed(client, admin_headers):
    assert upload(client, admin_headers, [row()]).status_code == 200
    original = saved(client, admin_headers)
    response = client.patch(
        "/admin/catalogue/drafts/" + SKU,
        headers=admin_headers,
        json={"revision": original["revision"], "source_values": {"sku": "OTHER-SKU"}},
    )
    assert response.status_code == 422
    assert saved(client, admin_headers) == original


@pytest.mark.parametrize("method", ["GET", "PATCH"])
def test_missing_draft_is_not_found(client, admin_headers, method):
    response = client.request(
        method,
        "/admin/catalogue/drafts/MISSING-SKU",
        headers=admin_headers,
        json={"revision": "a" * 64, "source_values": {"stock": "1"}} if method == "PATCH" else None,
    )
    assert response.status_code == 404
