"""Inactive-by-default account freeze marker for deletion processing."""

import sqlalchemy as sa

from alembic import op

revision = "0045_deletion_freeze"
down_revision = "0044_deletion_confirmation"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("deletion_frozen_at", sa.DateTime(), nullable=True))


def downgrade():
    count = (
        op.get_bind()
        .execute(sa.text("SELECT COUNT(*) FROM users WHERE deletion_frozen_at IS NOT NULL"))
        .scalar_one()
    )
    if count:
        raise RuntimeError("Do not reactivate frozen customer accounts")
    op.drop_column("users", "deletion_frozen_at")
