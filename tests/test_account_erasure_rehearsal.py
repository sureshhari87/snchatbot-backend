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
    ComplaintTicket,
    OrderSnapshot,
    PhoneAuthIdentity,
    PhoneOtpChallenge,
    RefreshToken,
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


def synthetic_tables(connection, user_id):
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
    return tables


def confirmed_rehearsal_counts(connection, user_id, ticket_id):
    tables = synthetic_tables(connection, user_id)
    tickets = tables["complaint_tickets"]
    ticket = connection.execute(
        select(tickets).where(
            tickets.c.id == ticket_id,
            tickets.c.user_id == user_id,
            tickets.c.category == "account_deletion",
        )
    ).first()
    if (
        ticket is None
        or ticket.status != "deletion_confirmed"
        or ticket.deletion_confirmed_at is None
        or ticket.deletion_auth_at is None
    ):
        raise ValueError("Confirmed customer request required")
    counts = inventory_account(connection, user_id)["associated_row_counts"]
    permitted = {*ERASE_ORDER, "complaint_tickets"}
    if counts.get("complaint_tickets") != 1 or any(
        count for name, count in counts.items() if name not in permitted
    ):
        raise ValueError("Financial, shared, or unclassified records require review")
    return counts


def rehearse_freeze(db, user_id, ticket_id):
    with db.begin_nested():
        counts = confirmed_rehearsal_counts(db.connection(), user_id, ticket_id)
        user = db.get(User, user_id)
        if user.deletion_frozen_at is None:
            user.deletion_frozen_at = main.utc_now()
        main.revoke_user_refresh_tokens(db, user_id, "account_deletion_rehearsal")
        db.flush()
        return counts


def rehearse_erasure(connection, user_id, *, ticket_id=None, expected_counts=None):
    tables = synthetic_tables(connection, user_id)
    users = tables["users"]
    names = ERASE_ORDER
    with connection.begin_nested():
        if ticket_id is None:
            counts = inventory_account(connection, user_id)["associated_row_counts"]
        else:
            counts = confirmed_rehearsal_counts(connection, user_id, ticket_id)
            frozen = connection.execute(
                select(users.c.deletion_frozen_at).where(users.c.id == user_id)
            ).scalar_one()
            if frozen is None or expected_counts is None or expected_counts != counts:
                raise ValueError("Freeze and unchanged reviewed inventory required")
            tokens = tables["refresh_tokens"]
            active = connection.execute(
                select(func.count())
                .select_from(tokens)
                .where(tokens.c.user_id == user_id, tokens.c.is_revoked == False)
            ).scalar_one()
            if active:
                raise ValueError("Revoke all sessions before erasure")
            names = (*ERASE_ORDER[:-1], "complaint_tickets", "users")
        if any(count for name, count in counts.items() if name not in names):
            raise ValueError("Financial, shared, or unclassified linked records require review")
        sessions = tables["chat_sessions"]
        owned_sessions = select(sessions.c.session_id).where(
            cast(sessions.c.user_id, String) == str(user_id)
        )
        identities = tables["phone_auth_identities"]
        owned_hashes = select(identities.c.phone_hash).where(identities.c.user_id == user_id)
        plan = []
        for name in names:
            table = tables[name]
            if name == "users":
                where = table.c.id == user_id
            elif name == "complaint_tickets":
                where = and_(table.c.id == ticket_id, table.c.user_id == user_id)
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


def make_confirmed_ticket(client, user):
    original = login(client, user.email)
    auth = {"Authorization": "Bearer " + original["access_token"]}
    ticket = client.post(
        "/complaints",
        headers=auth,
        json={
            "category": "account_deletion",
            "message": "Synthetic rehearsal",
            "priority": "high",
        },
    ).json()
    # Ensure the signed millisecond timestamp is strictly after the request.
    request_finished_ms = main.time.time_ns() // 1_000_000
    deadline = main.time.monotonic() + 2
    while main.time.time_ns() // 1_000_000 <= request_finished_ms:
        assert main.time.monotonic() < deadline, "Clock did not advance"
        main.time.sleep(0.002)
    fresh = login(client, user.email)
    result = client.post(
        f"/account-deletion-requests/{ticket['id']}/confirm",
        headers={"Authorization": "Bearer " + fresh["access_token"]},
        json={"confirm": True},
    )
    assert result.status_code == 200, result.text
    return ticket["id"], original, fresh


def test_confirm_freeze_revoke_then_erase(client, db):
    target = synthetic_user(db, "complete")
    other = synthetic_user(db, "preserve")
    user_id, other_id = target.id, other.id
    ticket_id, original, fresh = make_confirmed_ticket(client, target)
    with pytest.raises(ValueError, match="Freeze"):
        rehearse_erasure(db.connection(), user_id, ticket_id=ticket_id)
    reviewed = rehearse_freeze(db, user_id, ticket_id)
    db.commit()
    assert db.query(RefreshToken).filter_by(user_id=user_id, is_revoked=False).count() == 0
    for tokens in (original, fresh):
        assert (
            client.get(
                "/me", headers={"Authorization": "Bearer " + tokens["access_token"]}
            ).status_code
            == 401
        )
    result = rehearse_erasure(
        db.connection(), user_id, ticket_id=ticket_id, expected_counts=reviewed
    )
    db.commit()
    db.expunge_all()
    assert result["users"] == result["complaint_tickets"] == 1
    assert db.get(User, user_id) is None
    assert db.get(ComplaintTicket, ticket_id) is None
    assert db.get(User, other_id) is not None


def test_confirmed_financial_history_prevents_freeze(client, db):
    target = synthetic_user(db, "financial-hold")
    ticket_id, _, _ = make_confirmed_ticket(client, target)
    db.add(
        OrderSnapshot(
            user_id=target.id,
            order_reference="order_synthetic_hold",
            total=100,
            currency="INR",
            status="placed",
        )
    )
    db.commit()
    with pytest.raises(ValueError, match="Financial"):
        rehearse_freeze(db, target.id, ticket_id)
    assert target.deletion_frozen_at is None
    assert db.query(OrderSnapshot).count() == 1


def test_changed_inventory_after_freeze_refuses_erasure(client, db):
    target = synthetic_user(db, "inventory-drift")
    ticket_id, _, _ = make_confirmed_ticket(client, target)
    counts = rehearse_freeze(db, target.id, ticket_id)
    db.commit()
    db.add(ChatSession(session_id="new-synthetic-chat", user_id=str(target.id)))
    db.commit()
    with pytest.raises(ValueError, match="unchanged"):
        rehearse_erasure(db.connection(), target.id, ticket_id=ticket_id, expected_counts=counts)
    assert db.get(User, target.id) is not None
    assert db.query(ChatSession).count() == 1
