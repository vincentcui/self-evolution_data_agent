"""migration_036 (mongo-cluster-auth-source): datasources.auth_source 列 + 存量 mongodb 回填.

PostgreSQL 真实库, 不 mock. 用独立 schema + search_path 隔离, 不建/删/改 public
schema 任何表 — 迁移函数以 current_schema() 判断列存在, 因此隔离 schema 才能
证明"重复执行不覆盖用户值"的行为。
"""

import os

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.db.schema_migrations import _ensure_datasources_auth_source_column

TEST_DATABASE_URL = os.environ.get(
    "IS_TEST_DATABASE_URL",
    "postgresql+asyncpg://postgres:postgres@localhost:5432/self_evolution_data_agent_test",
)

SCHEMA = "mig036"


@pytest_asyncio.fixture
async def mig_engine():
    """独立 schema + 最小骨架 datasources 表 (无 auth_source 列的存量形态)."""
    eng = create_async_engine(
        TEST_DATABASE_URL, connect_args={"server_settings": {"search_path": SCHEMA}},
    )
    async with eng.begin() as conn:
        await conn.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
        await conn.execute(text(f"CREATE SCHEMA {SCHEMA}"))
        await conn.execute(text(
            "CREATE TABLE datasources (id SERIAL PRIMARY KEY, "
            "db_type VARCHAR(20) NOT NULL, database VARCHAR(100) NOT NULL)"
        ))
        await conn.execute(text(
            "INSERT INTO datasources (db_type, database) "
            "VALUES ('mongodb', 'orders_db'), ('mysql', 'shop_db')"
        ))
    yield eng
    async with eng.begin() as conn:
        await conn.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
    await eng.dispose()


@pytest.mark.asyncio
async def test_migration_036_backfills_mongodb_rows_with_database(mig_engine):
    """首次迁移: mongodb 行回填 database, 其余行默认 admin; 列为 NOT NULL DEFAULT 'admin'."""
    await _ensure_datasources_auth_source_column(mig_engine)

    async with mig_engine.connect() as conn:
        rows = (await conn.execute(text(
            "SELECT db_type, auth_source FROM datasources"
        ))).all()
        assert {db_type: auth_source for db_type, auth_source in rows} == {
            "mongodb": "orders_db",
            "mysql": "admin",
        }

        meta = (await conn.execute(text(
            "SELECT is_nullable, column_default FROM information_schema.columns "
            "WHERE table_schema = :schema AND table_name = 'datasources' "
            "AND column_name = 'auth_source'"
        ), {"schema": SCHEMA})).one_or_none()
        assert meta is not None
        is_nullable, column_default = meta
        assert is_nullable == "NO"
        assert "admin" in column_default


@pytest.mark.asyncio
async def test_migration_036_rerun_keeps_user_value(mig_engine):
    """重复执行: 用户改过的 auth_source 不被回填覆盖, 非 mongodb 行仍为默认 admin."""
    await _ensure_datasources_auth_source_column(mig_engine)
    async with mig_engine.begin() as conn:
        await conn.execute(text(
            "UPDATE datasources SET auth_source = 'auth_db' WHERE db_type = 'mongodb'"
        ))

    await _ensure_datasources_auth_source_column(mig_engine)

    async with mig_engine.connect() as conn:
        rows = (await conn.execute(text(
            "SELECT db_type, auth_source FROM datasources"
        ))).all()
        mapping = {db_type: auth_source for db_type, auth_source in rows}
    assert mapping["mongodb"] == "auth_db"   # 用户值未被回填覆盖
    assert mapping["mysql"] == "admin"       # 非 mongodb 行保持默认


@pytest.mark.asyncio
async def test_migration_036_server_default_applies_to_raw_insert(mig_engine):
    """迁移后列为 NOT NULL DEFAULT 'admin': 裸 INSERT 不传 auth_source → 落 admin."""
    await _ensure_datasources_auth_source_column(mig_engine)

    async with mig_engine.begin() as conn:
        await conn.execute(text(
            "INSERT INTO datasources (db_type, database) VALUES ('oracle', 'svc')"
        ))

    async with mig_engine.connect() as conn:
        value = await conn.scalar(text(
            "SELECT auth_source FROM datasources WHERE db_type = 'oracle'"
        ))
        assert value == "admin"
