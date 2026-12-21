from models import ComplaintTicket, LeadCapture, User


def submit(client, headers):
    return client.post(
        "/complaints",
        headers=headers,
        json={
            "category": "account_deletion",
            "message": "Synthetic erasure request",
            "priority": "high",
        },
    )


def test_request_idempotent_and_not_copied_into_leads(client, db, auth_headers):
    baseline = db.query(LeadCapture).count()
    first = submit(client, auth_headers)
    assert first.status_code == 200
    assert first.json()["status"] == "deletion_requested"
    second = submit(client, auth_headers)
    assert second.status_code == 200 and first.json()["id"] == second.json()["id"]
    assert db.query(ComplaintTicket).count() == 1
    assert db.query(LeadCapture).count() == baseline


def test_only_staff_can_review_and_generic_close_refused(client, auth_headers, admin_headers, db):
    ticket = submit(client, auth_headers).json()
    path = "/admin/account-deletion-requests/" + str(ticket["id"])
    assert client.post(path + "/review", headers=auth_headers).status_code == 403
    assert client.get(path + "/inventory", headers=admin_headers).status_code == 409
    assert (
        client.patch(
            "/admin/complaints/" + str(ticket["id"]),
            headers=admin_headers,
            json={"status": "closed"},
        ).status_code
        == 409
    )
    result = client.post(path + "/review", headers=admin_headers)
    assert result.status_code == 200 and not result.json()["erasure_completed"]
    inventory = client.get(path + "/inventory", headers=admin_headers)
    assert inventory.status_code == 200
    assert inventory.json()["associated_row_counts"]["users"] == 1
    assert inventory.json()["erasure_authorized"] is False
    assert db.query(User).filter_by(id=ticket["user_id"]).first() is not None
    assert client.get("/me", headers=auth_headers).status_code == 200


def test_legacy_closed_ticket_requires_review(
    client, auth_headers, admin_headers, db, verified_user
):
    ticket = ComplaintTicket(
        user_id=verified_user.id,
        category="account_deletion",
        message="Legacy synthetic",
        status="closed",
    )
    db.add(ticket)
    db.commit()
    queue = client.get("/admin/account-deletion-requests", headers=admin_headers)
    assert queue.status_code == 200
    assert queue.json()[0]["status"] == "legacy_needs_review"
    response = submit(client, auth_headers)
    assert response.status_code == 200
    assert response.json()["id"] == ticket.id
    assert response.json()["status"] == "deletion_requested"


def test_ordinary_complaint_unchanged(client, auth_headers, admin_headers, db):
    baseline = db.query(LeadCapture).count()
    result = client.post(
        "/complaints",
        headers=auth_headers,
        json={"category": "general", "message": "Synthetic ordinary issue"},
    )
    assert result.status_code == 200
    assert db.query(LeadCapture).count() == baseline + 1
    path = "/admin/complaints/" + str(result.json()["id"])
    assert client.patch(path, headers=admin_headers, json={"status": "closed"}).status_code == 200


def test_admin_account_cannot_submit_customer_erasure(client, admin_headers):
    assert submit(client, admin_headers).status_code == 403
