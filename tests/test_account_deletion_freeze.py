from datetime import timedelta

import main
from models import EmailVerificationToken, PasswordResetToken, RefreshToken, User, utc_now
from tests.test_account_deletion_confirmation import headers, login
from tests.test_phone_otp_auth import enable_otp


def freeze(db, user):
    user.deletion_frozen_at = utc_now()
    db.commit()


def count_tokens(db, user):
    return db.query(RefreshToken).filter_by(user_id=user.id).count()


def test_frozen_account_rejects_password_refresh_and_existing_access(
    client, db, user_data, verified_user
):
    tokens = login(client, user_data)
    assert client.get("/me", headers=headers(tokens)).status_code == 200
    freeze(db, verified_user)
    total = count_tokens(db, verified_user)
    assert client.get("/me", headers=headers(tokens)).status_code == 401
    assert (
        client.post("/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code == 401
    )
    assert (
        client.post(
            "/login", data={"username": user_data["email"], "password": user_data["password"]}
        ).status_code
        == 403
    )
    assert count_tokens(db, verified_user) == total
    main.revoke_user_refresh_tokens(db, verified_user.id, "account_deletion")
    db.commit()
    assert db.query(RefreshToken).filter_by(user_id=verified_user.id, is_revoked=False).count() == 0
    assert db.get(User, verified_user.id) is not None


def test_frozen_phone_identity_cannot_issue_new_session(client, db, monkeypatch):
    enable_otp(monkeypatch)
    phone = "9876543210"

    def attempt():
        assert client.post("/auth/otp/request", json={"phone": phone}).status_code == 200
        return client.post("/auth/otp/verify", json={"phone": phone, "otp": "123456"})

    initial = attempt()
    assert initial.status_code == 200
    user = db.query(User).filter(User.email.like("phone_%@phone.sona.invalid")).one()
    freeze(db, user)
    total = count_tokens(db, user)
    assert attempt().status_code == 403
    assert count_tokens(db, user) == total
    assert client.get("/me", headers=headers(initial.json())).status_code == 401


def test_frozen_firebase_identity_cannot_be_reopened(client, db, monkeypatch):
    monkeypatch.setattr(
        main,
        "verify_firebase_id_token",
        lambda token: {
            "sub": "synthetic-firebase-user",
            "email": "synthetic-firebase@example.invalid",
            "email_verified": True,
        },
    )
    body = {"id_token": "synthetic-firebase-token-for-tests"}
    first = client.post("/auth/firebase", json=body)
    assert first.status_code == 200
    user = db.query(User).filter_by(email="synthetic-firebase@example.invalid").one()
    freeze(db, user)
    total = count_tokens(db, user)
    assert client.post("/auth/firebase", json=body).status_code == 403
    assert count_tokens(db, user) == total


def test_frozen_account_cannot_reset_password_or_verify_email(client, db, verified_user):
    raw = "synthetic-test-reset-token-only"
    expires = utc_now() + timedelta(minutes=15)
    db.add(
        PasswordResetToken(
            user_id=verified_user.id, token_hash=main.hash_reset_token(raw), expires_at=expires
        )
    )
    db.add(
        EmailVerificationToken(
            user_id=verified_user.id, token_hash=main.hash_opaque_token(raw), expires_at=expires
        )
    )
    db.commit()
    freeze(db, verified_user)
    before = verified_user.hashed_password
    result = client.post("/reset-password", json={"token": raw, "new_password": "New-Test-Pass123"})
    assert result.status_code == 400
    assert client.post("/verify-email", json={"token": raw}).status_code == 400
    assert verified_user.hashed_password == before
