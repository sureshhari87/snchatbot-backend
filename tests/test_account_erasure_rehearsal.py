"""A destructive rehearsal limited to synthetic in-memory SQLite accounts."""

import os
from datetime import timedelta

import pytest
from sqlalchemy import MetaData, String, and_, cast, delete, func, or_, select

import main
from account_deletion_inventory import inventory_account
from models import (
    ChatMessage,
    ChatSession,
    OrderSnapshot,
    PhoneAuthIdentity,
    PhoneOtpChallenge,
    User,
)

ERASE_ORDER = (
    "response_feedback",
    "chat_response_analytics",
    "chat_messages",
    "chat_sessions",
    "phone_otp_challenges",
    "phone_auth_identities",
    "push_devices",
    "refresh_tokens",
    "email_verification_tokens",
    "password_reset_tokens",
    "customer_contact_challenges",
    "commerce_cart_items",
    "wishlist_items",
    "save_for_later_items",
    "recently_viewed_products",
    "notification_settings",
    "user_addresses",
    "customer_profiles",
    "users",
)


def rehearse_erasure(connection, user_id):
    if (
        os.environ.get("APP_ENV") != "test"
        or os.environ.get("TESTING") != "1"
        or connection.dialect.name != "sqlite"
        or connection.engine.url.database not in (None, "", ":memory:")
    ):
        raise RuntimeError("Only isolated in-memory SQLite tests are permitted")
    metadata = MetaData()
    metadata.reflect(bind=connection)
    tables = metadata.tables
    users = tables["users"]
    account = connection.execute(
        select(users.c.username, users.c.email, users.c.is_admin).where(users.c.id == user_id)
    ).first()
    if (
        account is None
        or account.is_admin
        or not account.username.startswith("deletion_rehearsal_")
        or not account.email.endswith("@example.invalid")
    ):
        raise ValueError("Only explicitly synthetic customer accounts are permitted")

    with connection.begin_nested():
        counts = inventory_account(connection, user_id)["associated_row_counts"]
        if any(count for name, count in counts.items() if name not in ERASE_ORDER):
            raise ValueError("Financial, shared, or unclassified linked records require review")
        sessions = tables["chat_sessions"]
        owned_sessions = select(sessions.c.session_id).where(
            cast(sessions.c.user_id, String) == str(user_id)
        )
        identities = tables["phone_auth_identities"]
        owned_hashes = select(identities.c.phone_hash).where(identities.c.user_id == user_id)
        plan = []
        for name in ERASE_ORDER:
            table = tables[name]
            if name == "users":
                where = table.c.id == user_id
            elif name == "phone_otp_challenges":
                where = table.c.phone_hash.in_(owned_hashes)
            elif name == "chat_messages":
                where = and_(
                    or_(cast(table.c.user_id, String) == str(user_id), table.c.user_id.is_(None)),
                    table.c.session_id.in_(owned_sessions),
                )
            else:
                where = cast(table.c.user_id, String) == str(user_id)
            actual = connection.execute(
                select(func.count()).select_from(table).where(where)
            ).scalar_one()
            if actual != counts.get(name, 0):
                raise ValueError("Shared ownership or incomplete linkage; erasure refused")
            plan.append((table, where, actual))

        deleted = {}
        for table, where, expected in plan:
            result = connection.execute(delete(table).where(where))
            if result.rowcount != expected:
                raise RuntimeError("Erasure count mismatch")
            deleted[table.name] = expected
        return deleted


def synthetic_user(db, suffix):
    user = User(
        username="deletion_rehearsal_" + suffix,
        email=suffix + "@example.invalid",
        hashed_password=main.hash_password("synthetic-delete-password"),
        is_verified=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def login(client, email):
    response = client.post(
        "/login", data={"username": email, "password": "synthetic-delete-password"}
    )
    assert response.status_code == 200
    return response.json()


def test_synthetic_erasure_and_old_session_rejection(client, db):
    target = synthetic_user(db, "erase-target")
    other = synthetic_user(db, "erase-other")
    target_id, target_email, other_id = target.id, target.email, other.id
    old = login(client, target_email)
    other_tokens = login(client, other.email)
    db.add_all(
        [
            ChatSession(session_id="owned-chat", user_id=str(target_id)),
            ChatSession(session_id="other-chat", user_id=str(other_id)),
            PhoneAuthIdentity(
                user_id=target_id,
                phone_hash="synthetic-hash",
                phone_masked="synthetic",
                verified_at=main.utc_now(),
            ),
            PhoneOtpChallenge(
                phone_hash="synthetic-hash",
                phone_masked="synthetic",
                otp_hash="synthetic-otp-hash",
                sent_at=main.utc_now(),
                expires_at=main.utc_now() + timedelta(minutes=5),
            ),
        ]
    )
    db.commit()
    db.add_all(
        [
            ChatMessage(session_id="owned-chat", role="user", content="Synthetic", user_id=None),
            ChatMessage(
                session_id="other-chat",
                role="user",
                content="Other synthetic",
                user_id=str(other_id),
            ),
        ]
    )
    db.commit()
    result = rehearse_erasure(db.connection(), target_id)
    db.commit()
    db.expunge_all()
    assert result["users"] == result["chat_messages"] == result["phone_otp_challenges"] == 1
    assert db.query(User).filter_by(id=target_id).first() is None
    assert db.query(ChatMessage).one().session_id == "other-chat"
    assert db.query(PhoneOtpChallenge).count() == 0
    assert (
        client.get(
            "/me", headers={"Authorization": "Bearer " + other_tokens["access_token"]}
        ).status_code
        == 200
    )
    assert (
        client.get("/me", headers={"Authorization": "Bearer " + old["access_token"]}).status_code
        == 401
    )
    assert client.post("/refresh", json={"refresh_token": old["refresh_token"]}).status_code == 401
    # Even deliberate synthetic reuse of the old numeric ID and email cannot revive the old session.
    db.add(
        User(
            id=target_id,
            username="deletion_rehearsal_recreated",
            email=target_email,
            hashed_password=main.hash_password("synthetic-delete-password"),
            is_verified=True,
        )
    )
    db.commit()
    fresh = login(client, target_email)
    assert (
        client.get("/me", headers={"Authorization": "Bearer " + fresh["access_token"]}).status_code
        == 200
    )
    assert (
        client.get("/me", headers={"Authorization": "Bearer " + old["access_token"]}).status_code
        == 401
    )


def test_financial_history_blocks_erasure(db):
    target = synthetic_user(db, "order-block")
    db.add(
        OrderSnapshot(
            user_id=target.id,
            order_reference="order_synthetic",
            total=100,
            currency="INR",
            status="placed",
        )
    )
    db.commit()
    before = inventory_account(db.connection(), target.id)
    with pytest.raises(ValueError, match="Financial"):
        rehearse_erasure(db.connection(), target.id)
    assert inventory_account(db.connection(), target.id) == before


def test_nonsynthetic_account_refused(db, verified_user):
    with pytest.raises(ValueError, match="synthetic"):
        rehearse_erasure(db.connection(), verified_user.id)
