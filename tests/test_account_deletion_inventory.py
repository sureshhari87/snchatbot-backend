from sqlalchemy import Boolean, Column, ForeignKey, Integer, MetaData, String, Table, create_engine

from account_deletion_inventory import inventory_account


def test_inventory_counts_only_associated_rows():
    engine = create_engine("sqlite://")
    metadata = MetaData()
    users = Table(
        "users",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("is_admin", Boolean, nullable=False),
    )
    orders = Table(
        "orders",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("user_id", ForeignKey("users.id")),
    )
    items = Table(
        "items",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("order_id", ForeignKey("orders.id")),
    )
    sessions = Table(
        "chat_sessions",
        metadata,
        Column("session_id", String, primary_key=True),
        Column("user_id", String),
    )
    messages = Table(
        "chat_messages",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("session_id", String),
        Column("user_id", String),
    )
    identities = Table(
        "phone_auth_identities",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("user_id", ForeignKey("users.id")),
        Column("phone_hash", String),
    )
    challenges = Table(
        "phone_otp_challenges",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("phone_hash", String),
    )
    audit = Table(
        "audit",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("actor_id", ForeignKey("users.id")),
    )
    Table("unlinked", metadata, Column("id", Integer, primary_key=True))
    metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(
            users.insert(), [{"id": 1, "is_admin": False}, {"id": 2, "is_admin": False}]
        )
        connection.execute(orders.insert(), [{"id": 1, "user_id": 1}, {"id": 2, "user_id": 2}])
        connection.execute(items.insert(), [{"id": 1, "order_id": 1}, {"id": 2, "order_id": 2}])
        connection.execute(
            sessions.insert(),
            [{"session_id": "s1", "user_id": "1"}, {"session_id": "s2", "user_id": "2"}],
        )
        connection.execute(
            messages.insert(),
            [
                {"id": 1, "session_id": "s1", "user_id": None},
                {"id": 2, "session_id": "s2", "user_id": "2"},
            ],
        )
        connection.execute(
            identities.insert(),
            [
                {"id": 1, "user_id": 1, "phone_hash": "h1"},
                {"id": 2, "user_id": 2, "phone_hash": "h2"},
            ],
        )
        connection.execute(
            challenges.insert(), [{"id": 1, "phone_hash": "h1"}, {"id": 2, "phone_hash": "h2"}]
        )
        connection.execute(audit.insert(), [{"id": 1, "actor_id": 1}, {"id": 2, "actor_id": 2}])
        result = inventory_account(connection, 1)
        assert all(
            result["associated_row_counts"][name] == 1
            for name in (
                "users",
                "orders",
                "items",
                "chat_sessions",
                "chat_messages",
                "phone_auth_identities",
                "phone_otp_challenges",
                "audit",
            )
        )
        assert "unlinked" in result["tables_without_known_account_path"]
        assert result["erasure_authorized"] is False
        # Repeated read must not modify any rows or reveal hashes or session ids.
        assert inventory_account(connection, 1) == result
        assert "h1" not in str(result) and "s1" not in str(result)


def test_inventory_real_application_schema(db, verified_user):
    result = inventory_account(db.connection(), verified_user.id)
    counts = result["associated_row_counts"]
    assert counts["users"] == 1
    for name in (
        "financial_reservations",
        "order_snapshot_items",
        "chat_messages",
        "phone_otp_challenges",
        "refresh_tokens",
        "push_devices",
        "wishlist_items",
    ):
        assert name in counts
    assert not result["erasure_authorized"]
