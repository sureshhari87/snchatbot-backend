import time

import main
from models import ComplaintTicket, User
from tests.test_account_deletion_requests import submit
from tests.test_phone_otp_auth import enable_otp


def headers(tokens):
    return {"Authorization": "Bearer " + tokens["access_token"]}


def login(client, user_data):
    result = client.post(
        "/login",
        data={"username": user_data["email"], "password": user_data["password"]},
    )
    assert result.status_code == 200
    return result.json()


def confirm(client, ticket, auth, value=True):
    return client.post(
        f"/account-deletion-requests/{ticket['id']}/confirm",
        headers=auth,
        json={"confirm": value},
    )


def test_password_confirmation_requires_new_login(
    client, db, auth_headers, user_data, admin_headers
):
    ticket = submit(client, auth_headers).json()
    assert confirm(client, ticket, auth_headers).status_code == 409
    assert confirm(client, ticket, auth_headers, 1).status_code == 422
    assert confirm(client, ticket, admin_headers).status_code == 403
    fresh = headers(login(client, user_data))
    result = confirm(client, ticket, fresh)
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "deletion_confirmed"
    assert result.json()["confirmed_at"] and not result.json()["erasure_completed"]
    db.expire_all()
    row = db.get(ComplaintTicket, ticket["id"])
    assert row.deletion_auth_at and row.deletion_confirmed_at
    assert db.get(User, ticket["user_id"]) is not None
    assert client.get("/me", headers=fresh).status_code == 200
    assert confirm(client, ticket, fresh).json() == result.json()
    assert submit(client, fresh).json()["status"] == "deletion_confirmed"
    path = f"/admin/account-deletion-requests/{ticket['id']}"
    assert (
        client.post(path + "/review", headers=admin_headers).json()["status"]
        == "deletion_confirmed"
    )
    assert (
        client.get(path + "/inventory", headers=admin_headers).json()["erasure_authorized"] is False
    )


def test_refresh_and_expired_proof_cannot_confirm(client, auth_headers, user_data):
    ticket = submit(client, auth_headers).json()
    tokens = login(client, user_data)
    refreshed = client.post("/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert refreshed.status_code == 200
    assert confirm(client, ticket, headers(refreshed.json())).status_code == 409

    claims = main.jwt.decode(tokens["access_token"], main.SECRET_KEY, algorithms=[main.ALGORITHM])
    claims["reauth_at_ms"] = time.time_ns() // 1_000_000 - 301_000
    expired = main.jwt.encode(claims, main.SECRET_KEY, algorithm=main.ALGORITHM)
    assert confirm(client, ticket, {"Authorization": "Bearer " + expired}).status_code == 409


def test_actual_phone_otp_confirmation(client, monkeypatch, db):
    enable_otp(monkeypatch)
    phone = "9876543210"

    def sign_in():
        assert client.post("/auth/otp/request", json={"phone": phone}).status_code == 200
        verified = client.post("/auth/otp/verify", json={"phone": phone, "otp": "123456"})
        assert verified.status_code == 200
        return headers(verified.json())

    original = sign_in()
    ticket = submit(client, original).json()
    assert confirm(client, ticket, original).status_code == 409
    result = confirm(client, ticket, sign_in())
    assert result.status_code == 200 and not result.json()["erasure_completed"]
    assert db.get(User, ticket["user_id"]) is not None


def test_firebase_exchange_does_not_grant_fresh_proof(client, monkeypatch):
    monkeypatch.setattr(
        main,
        "verify_firebase_id_token",
        lambda token: {
            "sub": "synthetic-firebase-user",
            "email": "synthetic-firebase@example.invalid",
            "email_verified": True,
        },
    )
    result = client.post("/auth/firebase", json={"id_token": "synthetic-firebase-token-for-tests"})
    assert result.status_code == 200
    tokens = result.json()
    ticket = submit(client, headers(tokens)).json()
    assert confirm(client, ticket, headers(tokens)).status_code == 409


def test_foreign_customer_cannot_confirm(client, auth_headers, db):
    ticket = submit(client, auth_headers).json()
    user = User(
        username="another_customer",
        email="another@example.com",
        hashed_password=main.hash_password("test-only-password"),
        is_verified=True,
        is_admin=False,
    )
    db.add(user)
    db.commit()
    credentials = login(client, {"email": user.email, "password": "test-only-password"})
    assert confirm(client, ticket, headers(credentials)).status_code == 404
    assert db.get(ComplaintTicket, ticket["id"]).status == "deletion_requested"
