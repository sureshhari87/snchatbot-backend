"""Record customer confirmation without performing erasure."""

import sqlalchemy as sa

from alembic import op

revision = "0044_deletion_confirmation"
down_revision = "0043_webhook_inbox"
branch_labels = None
depends_on = None


def upgrade():
    for name in ("deletion_requested_at", "deletion_auth_at", "deletion_confirmed_at"):
        op.add_column("complaint_tickets", sa.Column(name, sa.DateTime(), nullable=True))


def downgrade():
    count = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT COUNT(*) FROM complaint_tickets WHERE deletion_confirmed_at IS NOT NULL"
            )
        )
        .scalar_one()
    )
    if count:
        raise RuntimeError("Preserve recorded deletion confirmations")
    for name in ("deletion_confirmed_at", "deletion_auth_at", "deletion_requested_at"):
        op.drop_column("complaint_tickets", name)
