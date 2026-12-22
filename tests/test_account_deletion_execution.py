import account_deletion_execution
import main
from models import AccountErasureReceipt, ComplaintTicket, User
from tests.test_account_deletion_staff_freeze import preview
from tests.test_account_erasure_rehearsal import make_confirmed_ticket, synthetic_user


def test_local_erasure_atomic_receipt_and_rollback(client, db, admin_headers, monkeypatch):
    target = synthetic_user(db, "receipt-target")
    other = synthetic_user(db, "receipt-other")
    uid, other_id = target.id, other.id
    ticket_id, original, fresh = make_confirmed_ticket(client, target)
    path = f"/admin/account-deletion-requests/{ticket_id}"
    body = preview(client, path, admin_headers)
    monkeypatch.delenv("ACCOUNT_DELETION_ERASURE_ENABLED", raising=False)
    assert client.post(path + "/erase-local", headers=admin_headers, json=body).status_code == 503
    monkeypatch.setenv("ACCOUNT_DELETION_ERASURE_ENABLED", "1")
    assert client.post(path + "/erase-local", headers=admin_headers, json=body).status_code == 409
    auth = {"Authorization": "Bearer " + fresh["access_token"]}
    assert client.post(path + "/erase-local", headers=auth, json=body).status_code == 403
    monkeypatch.setenv("ACCOUNT_DELETION_FREEZE_ENABLED", "1")
    assert client.post(path + "/freeze", headers=admin_headers, json=body).status_code == 200
    body = preview(client, path, admin_headers)
    with monkeypatch.context() as m:
        m.setattr(main, "APP_ENV", "staging")
        assert (
            client.post(path + "/erase-local", headers=admin_headers, json=body).status_code == 503
        )
    stale = {"confirm": True, "reviewed_counts": dict(body["reviewed_counts"], users=2)}
    assert client.post(path + "/erase-local", headers=admin_headers, json=stale).status_code == 409

    def fail_receipt():
        raise RuntimeError("Synthetic receipt failure")

    with monkeypatch.context() as m:
        m.setattr(account_deletion_execution, "uuid4", fail_receipt)
        assert (
            client.post(path + "/erase-local", headers=admin_headers, json=body).status_code == 503
        )
    db.expire_all()
    assert db.get(User, uid) is not None
    assert db.get(ComplaintTicket, ticket_id) is not None
    assert db.query(AccountErasureReceipt).count() == 0
    result = client.post(path + "/erase-local", headers=admin_headers, json=body)
    assert result.status_code == 200, result.text
    receipt = result.json()
    assert receipt["local_erasure_completed"] and receipt["external_cleanup_pending"]
    assert not receipt["erasure_completed"]
    db.expire_all()
    assert db.get(User, uid) is None
    assert db.get(User, other_id) is not None
    assert db.get(ComplaintTicket, ticket_id) is None
    audit = db.get(AccountErasureReceipt, receipt["receipt_id"])
    assert audit.deleted_counts["users"] == audit.deleted_counts["complaint_tickets"] == 1
    assert audit.external_cleanup_pending
    assert len(audit.id) == 32
    assert (
        client.get(
            "/me", headers={"Authorization": "Bearer " + original["access_token"]}
        ).status_code
        == 401
    )
    assert client.post(path + "/erase-local", headers=admin_headers, json=body).status_code == 409
    assert db.query(AccountErasureReceipt).count() == 1
