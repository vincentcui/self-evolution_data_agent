"""DataSource.auth_source 列: INSERT 未显式传值 → 落库默认 admin."""

import pytest

from app.models.namespace import DataSource, Namespace


@pytest.mark.asyncio
async def test_auth_source_defaults_to_admin_on_insert(db):
    """ORM default: 建源不传 auth_source → flush + refresh 后为 admin."""
    ns = Namespace(name="ns_auth_src", slug="ns-auth-src")
    db.add(ns)
    await db.flush()

    ds = DataSource(
        namespace_id=ns.id,
        db_type="mongodb",
        host="mongo-a.internal",
        port=27017,
        database="orders_db",
        username="ro_user",
        password="p",
        timezone="Asia/Shanghai",
    )
    db.add(ds)
    await db.flush()
    await db.refresh(ds)

    assert ds.auth_source == "admin"
