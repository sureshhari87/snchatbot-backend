"""Retain a minimal local erasure receipt without customer identity."""

import sqlalchemy as sa

from alembic import op

revision = "0046_deletion_receipt"
down_revision = "0045_deletion_freeze"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "account_erasure_receipts",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("deleted_counts", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("external_cleanup_pending", sa.Boolean(), nullable=False),
    )


def downgrade():
    count = (
        op.get_bind().execute(sa.text("SELECT COUNT(*) FROM account_erasure_receipts")).scalar_one()
    )
    if count:
        raise RuntimeError("Preserve recorded account erasure receipts")
    op.drop_table("account_erasure_receipts")
