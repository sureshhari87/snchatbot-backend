from models import AppConfigEntry


def test_private_draft_is_hidden_and_cannot_be_changed_via_config(client, admin_headers, db):
    entry = AppConfigEntry(
        key="catalogue.preparation.SYNTHETIC", value="private-test", is_public=True
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    listing = client.get("/admin/config", headers=admin_headers)
    assert listing.status_code == 200
    assert all(item["key"].lower() != entry.key.lower() for item in listing.json())
    mobile = client.get("/mobile/config")
    assert mobile.status_code == 200
    assert entry.key not in mobile.json()["public_config"]
    for method, path, body in [
        (
            "post",
            "/admin/config",
            {"key": "CATALOGUE.PREPARATION.BLOCKED", "value": "x", "is_public": False},
        ),
        ("patch", f"/admin/config/{entry.id}", {"value": "changed"}),
        ("delete", f"/admin/config/{entry.id}", None),
    ]:
        response = client.request(method, path, headers=admin_headers, json=body)
        assert response.status_code == 422
    db.refresh(entry)
    assert entry.value == "private-test"


def test_private_draft_endpoints_are_installed_and_auth_required(client):
    response = client.get("/admin/catalogue/drafts")
    assert response.status_code in (401, 403)
