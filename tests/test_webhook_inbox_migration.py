import importlib.util
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from tests.test_webhook_inbox import save


def migration():
    root = Path(__file__).resolve().parents[1]
    path = root / "alembic/versions/0043_webhook_inbox.py"
    spec = importlib.util.spec_from_file_location("isolated_inbox_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_new_migration_is_the_only_head():
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    scripts = ScriptDirectory.from_config(config)
    assert scripts.get_heads() == ["0046_deletion_receipt"]
    assert scripts.get_revision("0046_deletion_receipt").down_revision == "0045_deletion_freeze"
    assert (
        scripts.get_revision("0045_deletion_freeze").down_revision == "0044_deletion_confirmation"
    )
    assert scripts.get_revision("0044_deletion_confirmation").down_revision == "0043_webhook_inbox"


def test_migration_upgrade_guard_and_empty_downgrade(tmp_path):
    engine = create_engine("sqlite:///" + str(tmp_path / "migration.sqlite"))
    module = migration()
    with engine.begin() as connection:
        module.op = Operations(MigrationContext.configure(connection))
        module.upgrade()
        assert set(inspect(connection).get_table_names()) == {
            "razorpay_inbox_events",
            "razorpay_inbox_jobs",
            "razorpay_inbox_workers",
        }
        module.downgrade()
        assert inspect(connection).get_table_names() == []
        module.upgrade()
    save(sessionmaker(bind=engine))
    with engine.begin() as connection:
        module.op = Operations(MigrationContext.configure(connection))
        with pytest.raises(RuntimeError, match="Refusing"):
            module.downgrade()
        assert connection.execute(text("SELECT COUNT(*) FROM razorpay_inbox_events")).scalar() == 1
        with pytest.raises(DBAPIError):
            connection.execute(text("DELETE FROM razorpay_inbox_events"))
    engine.dispose()
