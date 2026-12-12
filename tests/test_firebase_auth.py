import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException

from main import hash_password
from models import RefreshToken, User


@pytest.fixture(scope="module")
def firebase_test_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def signed_firebase_token(monkeypatch, firebase_test_key):
    import main

    project = "sona-test-firebase-project"
    public = (
        firebase_test_key.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode("ascii")
    )
    monkeypatch.setattr(main, "FIREBASE_AUTH_ENABLED", True)
    monkeypatch.setattr(main, "FIREBASE_PROJECT_ID", project)
    monkeypatch.setattr(main, "FIREBASE_REQUIRE_EMAIL_VERIFIED", True)
    monkeypatch.setattr(
        main,
        "fetch_firebase_public_certs",
        lambda force_refresh=False: {"offline-firebase-test-key": public},
    )

    def issue(**updates):
        now = int(time.time())
        payload = {
            "aud": project,
            "iss": f"https://securetoken.google.com/{project}",
            "sub": "signedOfflineFirebaseUid",
            "email": "signed.firebase@example.com",
            "email_verified": True,
            "exp": now + 3600,
            "iat": now - 1,
            "auth_time": now - 10,
            **updates,
        }
        private = firebase_test_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        return main.jwt.encode(
            payload, private, algorithm="RS256", headers={"kid": "offline-firebase-test-key"}
        )

    return issue


def firebase_payload(email="firebase.user@example.com", uid="firebaseUid123"):
    return {
        "aud": "sona-test-firebase-project",
        "iss": "https://securetoken.google.com/sona-test-firebase-project",
        "sub": uid,
        "email": email,
        "email_verified": True,
    }


def test_firebase_auth_creates_verified_sona_user(client, db, monkeypatch):
    import main

    monkeypatch.setattr(main, "verify_firebase_id_token", lambda token: firebase_payload())

    response = client.post("/auth/firebase", json={"id_token": "firebase-id-token-for-tests"})

    assert response.status_code == 200
    body = response.json()
    assert body["access_token"]
    assert body["refresh_token"]
    assert body["token_type"] == "bearer"

    user = db.query(User).filter(User.email == "firebase.user@example.com").one()
    assert user.is_verified is True
    assert user.is_admin is False
    assert user.firebase_uid == "firebaseUid123"
    assert user.auth_provider == "firebase"
    assert db.query(RefreshToken).filter(RefreshToken.user_id == user.id).count() == 1

    me = client.get("/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json()["email"] == "firebase.user@example.com"


def test_firebase_auth_reuses_existing_email_and_marks_verified(client, db, monkeypatch):
    import main

    existing = User(
        username="firebase_existing",
        email="existing.firebase@example.com",
        hashed_password=hash_password("testpass123"),
        is_verified=False,
    )
    db.add(existing)
    db.commit()

    monkeypatch.setattr(
        main,
        "verify_firebase_id_token",
        lambda token: firebase_payload("existing.firebase@example.com", "uidExisting"),
    )

    response = client.post("/auth/firebase", json={"id_token": "firebase-id-token-for-tests"})

    assert response.status_code == 200
    users = db.query(User).filter(User.email == "existing.firebase@example.com").all()
    assert len(users) == 1
    assert users[0].id == existing.id
    assert users[0].is_verified is True
    assert users[0].firebase_uid == "uidExisting"
    assert users[0].auth_provider == "firebase"


def test_firebase_auth_creates_and_reuses_phone_only_customer(client, db, monkeypatch):
    import main

    payload = {
        "aud": "sona-test-firebase-project",
        "iss": "https://securetoken.google.com/sona-test-firebase-project",
        "sub": "firebasePhoneUid123",
        "phone_number": "+919876543210",
    }
    monkeypatch.setattr(main, "verify_firebase_id_token", lambda token: payload)

    first = client.post("/auth/firebase", json={"id_token": "firebase-phone-token-one"})
    second = client.post("/auth/firebase", json={"id_token": "firebase-phone-token-two"})

    assert first.status_code == 200
    assert second.status_code == 200
    users = db.query(User).filter(User.email.like("phone_%@phone.sona.invalid")).all()
    assert len(users) == 1
    assert users[0].is_verified is True
    assert users[0].is_admin is False
    assert users[0].firebase_uid == "firebasePhoneUid123"


def test_firebase_auth_rejects_conflicting_existing_uid(client, db, monkeypatch):
    import main

    existing = User(
        username="firebase_conflict",
        email="conflict.firebase@example.com",
        hashed_password=hash_password("testpass123"),
        is_verified=True,
        firebase_uid="originalUid",
        auth_provider="firebase",
    )
    db.add(existing)
    db.commit()

    monkeypatch.setattr(
        main,
        "verify_firebase_id_token",
        lambda token: firebase_payload("conflict.firebase@example.com", "otherUid"),
    )

    response = client.post("/auth/firebase", json={"id_token": "firebase-id-token-for-tests"})

    assert response.status_code == 409
    assert response.json()["detail"] == "Firebase identity does not match this user"


def test_firebase_phone_identity_is_stable_and_does_not_expose_phone_number():
    import main

    first = main.firebase_email_for_identity({"sub": "uid-one"})
    second = main.firebase_email_for_identity({"sub": "uid-one"})

    assert first == second
    assert first.endswith("@phone.sona.invalid")
    assert "uid-one" not in first


def test_firebase_auth_validation_failure_returns_401(client, monkeypatch):
    import main

    def reject(_token):
        raise HTTPException(status_code=401, detail="Invalid Firebase token")

    monkeypatch.setattr(main, "verify_firebase_id_token", reject)

    response = client.post("/auth/firebase", json={"id_token": "bad-firebase-token-for-tests"})

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid Firebase token"


def test_mobile_config_reports_firebase_token_auth(client, monkeypatch):
    import main

    monkeypatch.setattr(main, "FIREBASE_AUTH_ENABLED", True)
    monkeypatch.setattr(main, "FIREBASE_PROJECT_ID", "sona-test-firebase-project")

    response = client.get("/mobile/config")

    assert response.status_code == 200
    body = response.json()
    assert body["capabilities"]["firebase_token_auth"] is True
    assert body["integrations"]["firebase_auth"]["enabled"] is True


def test_signed_firebase_claims_cannot_grant_sql_admin(client, db, signed_firebase_token):
    token = signed_firebase_token(admin=True, is_admin=True, role="admin")
    response = client.post("/auth/firebase", json={"id_token": token})
    assert response.status_code == 200
    user = db.query(User).filter_by(email="signed.firebase@example.com").one()
    assert user.is_admin is False
    headers = {"Authorization": "Bearer " + response.json()["access_token"]}
    assert client.get("/admin/capabilities", headers=headers).status_code == 403


@pytest.mark.parametrize("email_verified", [False, True])
def test_existing_sql_admin_requires_verified_firebase_email(
    client, db, signed_firebase_token, email_verified
):
    admin = User(
        username="staging_sql_admin",
        email="sql.admin@example.com",
        hashed_password=hash_password("testpass123"),
        is_verified=True,
        is_admin=True,
    )
    db.add(admin)
    db.commit()
    response = client.post(
        "/auth/firebase",
        json={"id_token": signed_firebase_token(email=admin.email, email_verified=email_verified)},
    )
    assert response.status_code == (200 if email_verified else 403)
    db.refresh(admin)
    assert admin.is_admin is True
    if not email_verified:
        assert admin.firebase_uid is None
        assert db.query(RefreshToken).count() == 0
    else:
        assert admin.firebase_uid == "signedOfflineFirebaseUid"
        headers = {"Authorization": "Bearer " + response.json()["access_token"]}
        assert client.get("/admin/capabilities", headers=headers).status_code == 200


@pytest.mark.parametrize(
    "updates",
    [
        {"aud": "different-project"},
        {"iss": "https://securetoken.google.com/different-project"},
        {"exp": 1},
    ],
)
def test_signed_firebase_tokens_reject_wrong_project_or_expiry(
    client, db, signed_firebase_token, updates
):
    response = client.post("/auth/firebase", json={"id_token": signed_firebase_token(**updates)})
    assert response.status_code == 401
    assert db.query(User).count() == 0
    assert db.query(RefreshToken).count() == 0


def test_signed_firebase_token_rejects_tampered_signature(client, db, signed_firebase_token):
    parts = signed_firebase_token().split(".")
    parts[2] = ("A" if parts[2][0] != "A" else "B") + parts[2][1:]
    response = client.post("/auth/firebase", json={"id_token": ".".join(parts)})
    assert response.status_code == 401
    assert db.query(User).count() == 0


def test_signed_phone_token_does_not_require_an_email(client, db, signed_firebase_token):
    token = signed_firebase_token(email=None, email_verified=False, phone_number="+919876543210")
    response = client.post("/auth/firebase", json={"id_token": token})
    assert response.status_code == 200
    user = db.query(User).filter_by(firebase_uid="signedOfflineFirebaseUid").one()
    assert user.email.endswith("@phone.sona.invalid")
    assert "9876543210" not in user.email
    assert user.is_admin is False
