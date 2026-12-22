import main
from models import OrderSnapshot, RefreshToken, User
from tests.test_account_erasure_rehearsal import make_confirmed_ticket, synthetic_user


def preview(client, path, admin_headers):
    response = client.get(path + "/inventory", headers=admin_headers)
    assert response.status_code == 200, response.text
    return {"confirm": True, "reviewed_counts": response.json()["associated_row_counts"]}


def test_staff_freeze_requires_explicit_enablement_and_fresh_inventory(
    client, db, admin_headers, monkeypatch
):
    target = synthetic_user(db, "staff-freeze")
    other = synthetic_user(db, "unaffected")
    uid, other_id = target.id, other.id
    ticket_id, original, fresh = make_confirmed_ticket(client, target)
    path = f"/admin/account-deletion-requests/{ticket_id}"
    body = preview(client, path, admin_headers)
    monkeypatch.delenv("ACCOUNT_DELETION_FREEZE_ENABLED", raising=False)
    assert client.post(path + "/freeze", headers=admin_headers, json=body).status_code == 503
    monkeypatch.setenv("ACCOUNT_DELETION_FREEZE_ENABLED", "1")
    with monkeypatch.context() as m:
        m.setattr(main, "APP_ENV", "production")
        assert client.post(path + "/freeze", headers=admin_headers, json=body).status_code == 503
    auth = {"Authorization": "Bearer " + fresh["access_token"]}
    assert client.post(path + "/freeze", headers=auth, json=body).status_code == 403
    assert (
        client.post(path + "/freeze", headers=admin_headers, json={"confirm": True}).status_code
        == 422
    )
    stale = {"confirm": True, "reviewed_counts": dict(body["reviewed_counts"], users=2)}
    assert client.post(path + "/freeze", headers=admin_headers, json=stale).status_code == 409
    db.expire_all()
    assert db.get(User, uid).deletion_frozen_at is None
    result = client.post(path + "/freeze", headers=admin_headers, json=body)
    assert result.status_code == 200, result.text
    assert result.json()["frozen"] is True and not result.json()["erasure_completed"]
    db.expire_all()
    assert db.get(User, uid).deletion_frozen_at is not None
    assert db.get(User, other_id).deletion_frozen_at is None
    assert db.query(RefreshToken).filter_by(user_id=uid, is_revoked=False).count() == 0
    for tokens in (original, fresh):
        assert (
            client.get(
                "/me", headers={"Authorization": "Bearer " + tokens["access_token"]}
            ).status_code
            == 401
        )
    assert client.post(path + "/freeze", headers=admin_headers, json=body).status_code == 409


def test_financial_history_refuses_staff_freeze(client, db, admin_headers, monkeypatch):
    monkeypatch.setenv("ACCOUNT_DELETION_FREEZE_ENABLED", "1")
    target = synthetic_user(db, "staff-financial")
    ticket_id, _, _ = make_confirmed_ticket(client, target)
    db.add(
        OrderSnapshot(
            user_id=target.id,
            order_reference="order_synthetic_review",
            total=100,
            currency="INR",
            status="placed",
        )
    )
    db.commit()
    path = f"/admin/account-deletion-requests/{ticket_id}"
    body = preview(client, path, admin_headers)
    result = client.post(path + "/freeze", headers=admin_headers, json=body)
    assert result.status_code == 409, result.text
    db.expire_all()
    assert target.deletion_frozen_at is None
    assert db.query(OrderSnapshot).count() == 1


def test_non_synthetic_customer_refuses_staff_freeze(client, db, admin_headers, monkeypatch):
    monkeypatch.setenv("ACCOUNT_DELETION_FREEZE_ENABLED", "1")
    target = synthetic_user(db, "staff-nonsynthetic")
    ticket_id, _, _ = make_confirmed_ticket(client, target)
    target.username = "ordinary_customer"
    db.commit()
    path = f"/admin/account-deletion-requests/{ticket_id}"
    response = client.post(
        path + "/freeze", headers=admin_headers, json=preview(client, path, admin_headers)
    )
    assert response.status_code == 409
    db.expire_all()
    assert target.deletion_frozen_at is None
