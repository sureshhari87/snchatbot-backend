"""Session boundaries using synthetic identities and the isolated test database."""

from datetime import timedelta

import pytest

import main
from models import RefreshToken, User, utc_now


def refresh_row(db, token):
    return db.query(RefreshToken).filter_by(token=token).one()


@pytest.fixture
def other_customer_pair(client, db):
    user = User(
        username="other_session_customer",
        email="other.session@example.test",
        hashed_password=main.hash_password("testpass123"),
        is_verified=True,
        is_admin=False,
    )
    db.add(user)
    db.commit()
    response = client.post("/login", data={"username": user.email, "password": "testpass123"})
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize(
    "path", ["/me", "/cart", "/admin/capabilities", "/notifications/unread-count"]
)
def test_refresh_token_cannot_authorize_access_routes(client, db, token_pair, path):
    response = client.get(path, headers={"Authorization": "Bearer " + token_pair["refresh_token"]})

    assert response.status_code == 401
    db.expire_all()
    assert refresh_row(db, token_pair["refresh_token"]).is_revoked is False
    assert db.query(RefreshToken).count() == 1


def test_access_token_cannot_rotate_refresh_session(client, db, token_pair):
    response = client.post("/refresh", json={"refresh_token": token_pair["access_token"]})

    assert response.status_code == 401
    db.expire_all()
    assert refresh_row(db, token_pair["refresh_token"]).is_revoked is False
    assert db.query(RefreshToken).count() == 1


def test_database_expired_refresh_is_revoked_without_replacement(client, db, token_pair):
    row = refresh_row(db, token_pair["refresh_token"])
    row.expires_at = utc_now() - timedelta(seconds=1)
    db.commit()

    response = client.post("/refresh", json={"refresh_token": token_pair["refresh_token"]})

    assert response.status_code == 401
    db.expire_all()
    row = refresh_row(db, token_pair["refresh_token"])
    assert row.is_revoked is True
    assert row.revoked_reason == "expired"
    assert row.replaced_by_token_id is None
    assert db.query(RefreshToken).count() == 1


def test_expired_refresh_jwt_does_not_use_or_rotate_a_current_database_row(
    client, db, verified_user
):
    token = main.create_refresh_token(
        {"sub": verified_user.email},
        expires_delta=timedelta(minutes=-1),
        jti="synthetic-expired-jti",
        family_id="synthetic-expired-family",
    )
    row = RefreshToken(
        user_id=verified_user.id,
        token=token,
        token_jti="synthetic-expired-jti",
        family_id="synthetic-expired-family",
        is_revoked=False,
        expires_at=utc_now() + timedelta(days=1),
    )
    db.add(row)
    db.commit()

    response = client.post("/refresh", json={"refresh_token": token})

    assert response.status_code == 401
    db.expire_all()
    row = refresh_row(db, token)
    assert row.last_used_at is None
    assert row.replaced_by_token_id is None
    assert db.query(RefreshToken).count() == 1


def test_expired_access_can_refresh_without_identity_or_permission_change(
    client, db, token_pair, verified_user
):
    expired_access = main.create_access_token(
        {"sub": verified_user.email}, expires_delta=timedelta(minutes=-1)
    )
    assert (
        client.get("/me", headers={"Authorization": "Bearer " + expired_access}).status_code == 401
    )

    rotated = client.post("/refresh", json={"refresh_token": token_pair["refresh_token"]})
    assert rotated.status_code == 200
    pair = rotated.json()
    headers = {"Authorization": "Bearer " + pair["access_token"]}
    profile = client.get("/me", headers=headers)

    assert profile.status_code == 200
    assert profile.json()["id"] == verified_user.id
    assert profile.json()["is_admin"] is False
    assert client.get("/admin/capabilities", headers=headers).status_code == 403
    db.expire_all()
    old = refresh_row(db, token_pair["refresh_token"])
    new = refresh_row(db, pair["refresh_token"])
    assert old.is_revoked is True and old.revoked_reason == "rotated"
    assert old.replaced_by_token_id == new.id
    assert new.parent_token_id == old.id
    assert new.family_id == old.family_id
    assert new.user_id == old.user_id == verified_user.id


def test_logout_cannot_revoke_another_customers_refresh_token(
    client, db, token_pair, other_customer_pair
):
    response = client.post(
        "/logout",
        headers={"Authorization": "Bearer " + token_pair["access_token"]},
        json={"refresh_token": other_customer_pair["refresh_token"]},
    )

    assert response.status_code == 200
    db.expire_all()
    assert refresh_row(db, other_customer_pair["refresh_token"]).is_revoked is False
    assert refresh_row(db, token_pair["refresh_token"]).is_revoked is False
    assert (
        client.post(
            "/refresh", json={"refresh_token": other_customer_pair["refresh_token"]}
        ).status_code
        == 200
    )


def test_logout_all_devices_does_not_revoke_another_customers_sessions(
    client, db, token_pair, other_customer_pair
):
    response = client.post(
        "/logout-all-devices", headers={"Authorization": "Bearer " + token_pair["access_token"]}
    )

    assert response.status_code == 200
    db.expire_all()
    assert refresh_row(db, token_pair["refresh_token"]).is_revoked is True
    assert refresh_row(db, other_customer_pair["refresh_token"]).is_revoked is False
    assert (
        client.post(
            "/refresh", json={"refresh_token": other_customer_pair["refresh_token"]}
        ).status_code
        == 200
    )
