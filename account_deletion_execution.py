"""Local synthetic erasure; deliberately unavailable outside isolated tests."""

import os
from uuid import uuid4

from sqlalchemy import MetaData, String, and_, cast, delete, func, or_, select

from account_deletion_inventory import inventory_account
from models import utc_now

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
    "complaint_tickets",
    "users",
)


def execute_local_erasure(db, ticket_id, actor_id, reviewed):
    conn = db.connection()
    if (
        os.environ.get("APP_ENV") != "test"
        or os.environ.get("TESTING") != "1"
        or os.environ.get("ACCOUNT_DELETION_ERASURE_ENABLED") != "1"
        or conn.dialect.name != "sqlite"
        or conn.engine.url.database not in (None, "", ":memory:")
    ):
        raise ValueError("Only explicitly enabled isolated synthetic erasure is permitted")
    metadata = MetaData()
    metadata.reflect(bind=conn)
    t = metadata.tables
    users, tickets = t["users"], t["complaint_tickets"]
    with db.begin_nested():
        actor = conn.execute(
            select(users.c.is_admin).where(users.c.id == actor_id)
        ).scalar_one_or_none()
        ticket = (
            conn.execute(
                select(tickets).where(
                    tickets.c.id == ticket_id, tickets.c.category == "account_deletion"
                )
            )
            .mappings()
            .first()
        )
        if (
            actor is not True
            or not ticket
            or ticket["status"] != "deletion_confirmed"
            or not ticket["deletion_confirmed_at"]
            or not ticket["deletion_auth_at"]
        ):
            raise ValueError("Staff-approved confirmed request required")
        uid = ticket["user_id"]
        owner = conn.execute(select(users).where(users.c.id == uid)).mappings().first()
        if (
            not owner
            or owner["is_admin"]
            or not owner["username"].startswith("deletion_rehearsal_")
            or not owner["email"].endswith("@example.invalid")
            or not owner["deletion_frozen_at"]
        ):
            raise ValueError("Frozen synthetic customer required")
        counts = inventory_account(conn, uid)["associated_row_counts"]
        if (
            counts != reviewed
            or counts.get("complaint_tickets") != 1
            or counts.get("users") != 1
            or any(n for k, n in counts.items() if k not in ERASE_ORDER)
        ):
            raise ValueError("Changed, financial, shared or unclassified inventory")
        tokens = t["refresh_tokens"]
        if conn.execute(
            select(func.count())
            .select_from(tokens)
            .where(tokens.c.user_id == uid, tokens.c.is_revoked.is_(False))
        ).scalar_one():
            raise ValueError("Revoke all sessions before erasure")
        sessions = t["chat_sessions"]
        owned_sessions = select(sessions.c.session_id).where(
            cast(sessions.c.user_id, String) == str(uid)
        )
        identities = t["phone_auth_identities"]
        owned_hashes = select(identities.c.phone_hash).where(identities.c.user_id == uid)
        plan = []
        for name in ERASE_ORDER:
            table = t[name]
            if name == "users":
                where = table.c.id == uid
            elif name == "complaint_tickets":
                where = and_(table.c.id == ticket_id, table.c.user_id == uid)
            elif name == "phone_otp_challenges":
                where = table.c.phone_hash.in_(owned_hashes)
            elif name == "chat_messages":
                where = and_(
                    or_(cast(table.c.user_id, String) == str(uid), table.c.user_id.is_(None)),
                    table.c.session_id.in_(owned_sessions),
                )
            else:
                where = cast(table.c.user_id, String) == str(uid)
            actual = conn.execute(select(func.count()).select_from(table).where(where)).scalar_one()
            if actual != counts.get(name, 0):
                raise ValueError("Ambiguous account ownership")
            plan.append((table, where, actual))
        deleted = {}
        for table, where, expected in plan:
            result = conn.execute(delete(table).where(where))
            if result.rowcount != expected:
                raise RuntimeError("Erasure row-count mismatch")
            deleted[table.name] = expected
        receipt_id = uuid4().hex
        conn.execute(
            t["account_erasure_receipts"]
            .insert()
            .values(
                id=receipt_id,
                actor_id=actor_id,
                deleted_counts=deleted,
                created_at=utc_now(),
                external_cleanup_pending=True,
            )
        )
        return {
            "receipt_id": receipt_id,
            "local_erasure_completed": True,
            "external_cleanup_pending": True,
            "erasure_completed": False,
        }
