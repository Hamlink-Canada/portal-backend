"""Credential selection and schema ordering for explicit Portal migrations."""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from rpt_common.migrate import upgrade as upgrade_common
from sqlalchemy import create_engine, text

from portal_backend.migrate_cli import _database_url
from portal_backend.migrate_cli import upgrade as upgrade_portal


def test_migration_url_precedence(tmp_path):
    url_file = tmp_path / "database-url"
    url_file.write_text("sqlite:///from-file.sqlite\n", encoding="utf-8")
    environment = {
        "PORTAL_MIGRATION_DATABASE_URL": "sqlite:///from-migration-env.sqlite",
        "PORTAL_DATABASE_URL": "sqlite:///from-app-env.sqlite",
    }

    assert _database_url(str(url_file), environment) == "sqlite:///from-file.sqlite"
    assert _database_url(environ=environment) == "sqlite:///from-migration-env.sqlite"
    assert _database_url(environ={"PORTAL_DATABASE_URL": "sqlite:///from-app-env.sqlite"}) == (
        "sqlite:///from-app-env.sqlite"
    )


def test_migration_url_requires_a_value():
    with pytest.raises(ValueError, match="PORTAL_MIGRATION_DATABASE_URL"):
        _database_url(environ={})


def test_migrations_accept_one_shared_database_url(tmp_path, monkeypatch):
    database_url = f"sqlite:///{tmp_path / 'shared.sqlite'}"
    monkeypatch.setenv("RPT_MIGRATION_DATABASE_URL", database_url)
    monkeypatch.setenv("PORTAL_MIGRATION_DATABASE_URL", database_url)

    upgrade_common(database_url)
    upgrade_portal(database_url)

    assert Path(tmp_path / "shared.sqlite").is_file()


def test_approval_downgrade_refuses_to_discard_data(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'shared.sqlite'}"
    upgrade_common(database_url)
    upgrade_portal(database_url)
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO personal_site_allowances (user_id, max_sites) VALUES ('alice', 1)"))
    config = Config()
    config.set_main_option("script_location", str(Path.cwd() / "migrations"))
    with engine.begin() as connection:
        config.attributes['connection'] = connection
        with pytest.raises(RuntimeError, match="cannot be safely downgraded"):
            command.downgrade(config, "portal_0001")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT max_sites FROM personal_site_allowances WHERE user_id='alice'")) == 1
    engine.dispose()
