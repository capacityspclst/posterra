"""Upgrading an existing database: create_schema() adds the columns a release
introduced, with their defaults, to tables that already hold rows."""

import os

import pytest
from sqlalchemy import text
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import create_async_engine

from posterra_platform import db

# Before 0.5.0, agents had no budget in dollars and no review columns.
OLD_AGENTS = """CREATE TABLE agents (
    flow_id VARCHAR(64) PRIMARY KEY, name VARCHAR(300), owner VARCHAR(200), owner_sub VARCHAR(200),
    workspace VARCHAR(200), status VARCHAR(20), key_alias VARCHAR(200), key_token VARCHAR(200),
    key_encrypted TEXT, endpoint_key_encrypted TEXT, models JSON, token_budget INTEGER,
    budget_duration VARCHAR(20), tpm_limit INTEGER, rpm_limit INTEGER, last_rotated_at TIMESTAMP,
    endpoint VARCHAR(500), published_at TIMESTAMP, updated_at TIMESTAMP)"""


@pytest.mark.parametrize("dialect", [postgresql.dialect(), sqlite.dialect()], ids=["postgresql", "sqlite"])
def test_string_defaults_are_quoted(dialect):
    cols = db.Agent.__table__.columns
    assert db.add_column_ddl("agents", cols["reviewed_by"], dialect).endswith("DEFAULT ''")
    assert db.add_column_ddl("agents", cols["review_note"], dialect).endswith("TEXT DEFAULT ''")
    assert db.add_column_ddl("agents", cols["budget_usd"], dialect).endswith("DEFAULT '0'")
    assert "DEFAULT" not in db.add_column_ddl("agents", cols["reviewed_at"], dialect)


OLD_ROW = "INSERT INTO agents (flow_id, name, owner, status) VALUES ('f1', 'Old agent', 'bo', 'published')"
NEW_COLUMNS = "SELECT budget_usd, reviewed_by, review_note, reviewed_at FROM agents"


async def _upgrade(url):
    eng = create_async_engine(url)
    async with eng.begin() as c:
        await c.execute(text("DROP TABLE IF EXISTS agents"))
        await c.execute(text(OLD_AGENTS))
        await c.execute(text(OLD_ROW))
        await c.run_sync(db._add_missing_columns)
    async with eng.begin() as c:
        row = (await c.execute(text(NEW_COLUMNS))).one()
        await c.execute(text("DROP TABLE agents"))
    await eng.dispose()
    return tuple(row)


async def test_upgrade_adds_columns_on_sqlite(tmp_path):
    assert await _upgrade(f"sqlite+aiosqlite:///{tmp_path}/old.db") == (0.0, "", "", None)


PG = os.environ.get("POSTERRA_TEST_POSTGRES_URL", "")


@pytest.mark.skipif(not PG, reason="set POSTERRA_TEST_POSTGRES_URL (postgresql+asyncpg://...) to run on PostgreSQL")
async def test_upgrade_adds_columns_on_postgres():
    assert await _upgrade(PG) == (0.0, "", "", None)
