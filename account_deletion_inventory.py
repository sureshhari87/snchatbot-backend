"""Read-only account data inventory. Never authorizes or performs erasure."""

from sqlalchemy import MetaData, String, and_, cast, func, literal, or_, select


def inventory_account(connection, user_id):
    if type(user_id) is not int or user_id <= 0:
        raise ValueError("A positive integer account ID is required")
    metadata = MetaData()
    metadata.reflect(bind=connection)
    tables = metadata.tables
    users = tables["users"]
    account = connection.execute(
        select(users.c.id, users.c.is_admin).where(users.c.id == user_id)
    ).first()
    if account is None or account.is_admin:
        raise ValueError("Customer account required")

    def related(name, row, path):
        if name == "users":
            return row.c.id == user_id
        checks = []
        # Text-backed chat user ids and integer account ids both occur in this schema.
        if "user_id" in row.c:
            checks.append(cast(row.c.user_id, String) == str(user_id))
        # These links are not necessarily backed by a database FK.
        links = [
            ("phone_otp_challenges", "phone_hash", "phone_auth_identities", "phone_hash"),
            ("chat_messages", "session_id", "chat_sessions", "session_id"),
            ("chat_response_analytics", "session_id", "chat_sessions", "session_id"),
            ("response_feedback", "session_id", "chat_sessions", "session_id"),
            ("response_feedback", "response_id", "chat_response_analytics", "response_id"),
        ]
        for child, child_key, parent, parent_key in links:
            if child != name or child_key not in row.c or parent not in tables or parent in path:
                continue
            parent_row = tables[parent].alias()
            parent_check = related(parent, parent_row, path + (parent,))
            if parent_check is not None and parent_key in parent_row.c:
                checks.append(
                    select(literal(1))
                    .select_from(parent_row)
                    .where(parent_check, parent_row.c[parent_key] == row.c[child_key])
                    .correlate(row)
                    .exists()
                )
        # Follow FK chains towards the account, including actor and shared ledger links.
        # A match is a review obligation, not proof that the row belongs exclusively to the user.
        for constraint in tables[name].foreign_key_constraints:
            elements = list(constraint.elements)
            parent = elements[0].column.table.name
            if parent not in tables or parent in path:
                continue
            parent_row = tables[parent].alias()
            parent_check = related(parent, parent_row, path + (parent,))
            if parent_check is None:
                continue
            join = and_(*[row.c[e.parent.name] == parent_row.c[e.column.name] for e in elements])
            checks.append(
                select(literal(1))
                .select_from(parent_row)
                .where(parent_check, join)
                .correlate(row)
                .exists()
            )
        return or_(*checks) if checks else None

    counts = {}
    no_path = []
    for name in sorted(tables):
        table = tables[name]
        row = table.alias()
        check = related(name, row, (name,))
        if check is None:
            no_path.append(name)
        else:
            counts[name] = connection.execute(
                select(func.count()).select_from(row).where(check)
            ).scalar_one()

    return {
        "associated_row_counts": counts,
        "tables_without_known_account_path": no_path,
        "erasure_authorized": False,
        "requires_manual_review": [
            "shared actor and financial record retention",
            "unlinked contact details and integration payloads",
            "provider data, media, logs and backups",
        ],
    }
