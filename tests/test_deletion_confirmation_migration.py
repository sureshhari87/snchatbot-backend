import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def migration():
    path = Path(__file__).resolve().parents[1] / "alembic/versions/0044_deletion_confirmation.py"
    spec = importlib.util.spec_from_file_location("deletion_confirmation_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_upgrade_preserves_existing_ticket_and_downgrade_protects_confirmation():
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            conn.execute(
                sa.text("CREATE TABLE complaint_tickets (id INTEGER PRIMARY KEY, status TEXT)")
            )
            conn.execute(sa.text("INSERT INTO complaint_tickets VALUES (1, 'deletion_requested')"))
            mod = migration()
            with Operations.context(MigrationContext.configure(conn)):
                mod.upgrade()
                row = conn.execute(sa.text("SELECT * FROM complaint_tickets")).mappings().one()
                assert row["status"] == "deletion_requested"
                assert row["deletion_confirmed_at"] is None
                mod.downgrade()
                mod.upgrade()
                conn.execute(
                    sa.text("UPDATE complaint_tickets SET deletion_confirmed_at = '2026-12-22'")
                )
                with pytest.raises(RuntimeError, match="Preserve recorded"):
                    mod.downgrade()
                assert conn.execute(
                    sa.text("SELECT deletion_confirmed_at FROM complaint_tickets")
                ).scalar_one()
    finally:
        engine.dispose()
