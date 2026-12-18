from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

import billing_b2c_models  # noqa: F401
import billing_document_models  # noqa: F401
import billing_models  # noqa: F401
import custom_design_balance_models  # noqa: F401
import custom_design_models  # noqa: F401
import custom_design_payments  # noqa: F401
import customer_profile  # noqa: F401
import delivery_draft_models  # noqa: F401
import inbox_broadcast_models  # noqa: F401
import models  # noqa: F401
import order_cancellation_models  # noqa: F401
import purchase_identity_models  # noqa: F401
import push_devices  # noqa: F401
import push_outbox  # noqa: F401
import referral_models  # noqa: F401
import review_photo_models  # noqa: F401
import rewards_vouchers_models  # noqa: F401
import rewards_vouchers_reservation_models  # noqa: F401
import voucher_funding_models  # noqa: F401
import webhook_inbox_models  # noqa: F401
from alembic import context
from config import DATABASE_URL
from database import Base

config = context.config
config.set_main_option("sqlalchemy.url", DATABASE_URL.replace("%", "%%"))

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline():
    context.configure(
        url=DATABASE_URL,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        transaction_per_migration=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            transaction_per_migration=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
