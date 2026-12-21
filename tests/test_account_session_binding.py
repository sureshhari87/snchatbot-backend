"""Synthetic account-session binding coverage; no provider calls."""

import main
from models import RefreshToken, User


def headers(token):
    return {"Authorization": "Bearer " + token}


def login(client, email, password):
    response = client.post("/login", data={"username": email, "password": password})
    assert response.status_code == 200
    return response.json()


def test_unbound_access_token_requires_refresh(client, verified_user, token_pair):
    legacy = main.create_access_token({"sub": verified_user.email})
    assert client.get("/me", headers=headers(legacy)).status_code == 401
    response = client.post("/refresh", json={"refresh_token": token_pair["refresh_token"]})
    assert response.status_code == 200
    assert client.get("/me", headers=headers(response.json()["access_token"])).status_code == 200


def test_rotation_keeps_session_and_logout_revokes_access(client, token_pair):
    first = token_pair["access_token"]
    result = client.post("/refresh", json={"refresh_token": token_pair["refresh_token"]})
    assert result.status_code == 200
    second = result.json()
    assert client.get("/me", headers=headers(first)).status_code == 200
    assert client.get("/me", headers=headers(second["access_token"])).status_code == 200
    assert (
        client.post(
            "/logout",
            headers=headers(second["access_token"]),
            json={"refresh_token": second["refresh_token"]},
        ).status_code
        == 200
    )
    assert client.get("/me", headers=headers(first)).status_code == 401
    assert client.get("/me", headers=headers(second["access_token"])).status_code == 401


def test_revoked_family_cannot_rebind_to_new_session(client, verified_user, token_pair, db):
    old = token_pair["access_token"]
    rows = db.query(RefreshToken).filter_by(user_id=verified_user.id).all()
    assert rows
    for row in rows:
        row.is_revoked = True
    db.commit()
    fresh = login(client, verified_user.email, "testpass123")
    assert client.get("/me", headers=headers(fresh["access_token"])).status_code == 200
    assert client.get("/me", headers=headers(old)).status_code == 401


def test_recreated_email_cannot_accept_old_access(client, verified_user, token_pair, db):
    original_email = verified_user.email
    verified_user.email = "retired-session-test@example.invalid"
    db.commit()
    new_user = User(
        username="new-session-owner",
        email=original_email,
        hashed_password=main.hash_password("synthetic-account-password"),
        is_verified=True,
    )
    db.add(new_user)
    db.commit()
    fresh = login(client, original_email, "synthetic-account-password")
    assert client.get("/me", headers=headers(fresh["access_token"])).status_code == 200
    assert client.get("/me", headers=headers(token_pair["access_token"])).status_code == 401
    assert (
        client.post("/refresh", json={"refresh_token": token_pair["refresh_token"]}).status_code
        == 401
    )
