"""MongoDB auth_source 经 HTTP 边界的完整链路: 默认值 → driver 可见值 → 落库 / 读面.

fake driver 记录收到的瞬态 DataSource, 断言到达 driver 层的是规范化后的值.
"""
from unittest.mock import patch

import pytest

from app.engine.drivers.base import ProbeResult
from app.models import DataSource, Namespace

_CREATE_BODY = {
    "db_type": "mongodb",
    "host": "mongo-a.internal:27017,mongo-b.internal:27017",
    "port": 27017,
    "database": "orders_db",
    "username": "ro_user",
    "password": "p",
    "description": "认证库链路",
    "timezone": "Asia/Shanghai",
}

_PROBE_BODY = {
    "db_type": "mongodb",
    "host": "a",
    "port": 27017,
    "database": "orders_db",
    "username": "ro_user",
    "password": "p",
}


class _RecordingDriver:
    """把收到的 ds 存到 seen, 返回连通结果 (probe / 建源共用)."""

    def __init__(self):
        self.seen = None

    async def fetch_db_profile(self, ds):
        self.seen = ds
        return {"connected": True, "version": "6.0.0", "object_count": 3,
                "profiled_at": "2026-12-16T10:00:00"}

    async def probe_connectivity(self, ds):
        self.seen = ds
        return ProbeResult(connected=True, detected_timezone="Asia/Shanghai")


async def _new_namespace(db, name: str) -> Namespace:
    ns = Namespace(name=name, slug=name)
    db.add(ns)
    await db.flush()
    return ns


# ── 建源 ──────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_mongodb_defaults_auth_source_to_admin(make_client, db):
    """省略 auth_source → 响应 / driver / 落库三处都是 admin; host 规范化为无空格无尾逗号."""
    ns = await _new_namespace(db, "auth-default")
    client = await make_client(role="super_admin", user_id=1)
    fake = _RecordingDriver()

    body = {**_CREATE_BODY,
            "host": " mongo-a.internal:27017 , mongo-b.internal:27017 ,"}
    with patch("app.api.namespace.get_driver", return_value=fake):
        resp = await client.post(f"/api/namespaces/{ns.id}/datasources", json=body)

    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["auth_source"] == "admin"
    assert data["host"] == "mongo-a.internal:27017,mongo-b.internal:27017"
    assert fake.seen.auth_source == "admin"
    assert fake.seen.host == "mongo-a.internal:27017,mongo-b.internal:27017"

    stored = await db.get(DataSource, data["id"])
    assert stored.auth_source == "admin"
    assert stored.host == "mongo-a.internal:27017,mongo-b.internal:27017"


@pytest.mark.asyncio
async def test_create_mongodb_keeps_custom_auth_source(make_client, db):
    """显式 auth_source (含首尾空白) → 规范化值贯通响应 / driver / 落库."""
    ns = await _new_namespace(db, "auth-custom")
    client = await make_client(role="super_admin", user_id=1)
    fake = _RecordingDriver()

    with patch("app.api.namespace.get_driver", return_value=fake):
        resp = await client.post(
            f"/api/namespaces/{ns.id}/datasources",
            json={**_CREATE_BODY, "auth_source": " auth_db "},
        )

    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["auth_source"] == "auth_db"
    assert fake.seen.auth_source == "auth_db"

    stored = await db.get(DataSource, data["id"])
    assert stored.auth_source == "auth_db"


@pytest.mark.asyncio
async def test_create_rejects_blank_host(make_client, db):
    """host 全空白 → 422, 不进入建源流程 (driver 不被调用)."""
    ns = await _new_namespace(db, "auth-blank-host")
    client = await make_client(role="super_admin", user_id=1)

    with patch("app.api.namespace.get_driver") as get_driver_mock:
        resp = await client.post(
            f"/api/namespaces/{ns.id}/datasources",
            json={**_CREATE_BODY, "host": " , "},
        )

    assert resp.status_code == 422, resp.text
    get_driver_mock.assert_not_called()


# ── probe ─────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_probe_passes_normalized_host_and_auth_source(make_client, db):
    """probe 透传给 driver 的是规范化 host + 用户填的 auth_source."""
    ns = await _new_namespace(db, "auth-probe")
    client = await make_client(role="super_admin", user_id=1)
    fake = _RecordingDriver()

    with patch("app.api.namespace.get_driver", return_value=fake):
        resp = await client.post(
            f"/api/namespaces/{ns.id}/datasources/probe",
            json={**_PROBE_BODY, "host": "a, b", "auth_source": "auth_db"},
        )

    assert resp.status_code == 200, resp.text
    assert resp.json()["connected"] is True
    assert fake.seen.host == "a,b"
    assert fake.seen.auth_source == "auth_db"


@pytest.mark.asyncio
async def test_probe_omitted_auth_source_reaches_driver_as_admin(make_client, db):
    """probe 省略 auth_source → driver 收到 admin (瞬态对象不走 ORM 默认值, 必须显式赋值)."""
    ns = await _new_namespace(db, "auth-probe-default")
    client = await make_client(role="super_admin", user_id=1)
    fake = _RecordingDriver()

    with patch("app.api.namespace.get_driver", return_value=fake):
        resp = await client.post(
            f"/api/namespaces/{ns.id}/datasources/probe", json=_PROBE_BODY,
        )

    assert resp.status_code == 200, resp.text
    assert fake.seen.auth_source == "admin"


# ── 读面 ──────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_list_datasources_returns_auth_source(make_client, db):
    """GET 列表透出落库的 auth_source, 仍不暴露 password."""
    ns = await _new_namespace(db, "auth-list")
    db.add(DataSource(
        namespace_id=ns.id, db_type="mongodb", host="mongo-a.internal", port=27017,
        database="orders_db", username="ro_user", password="p",
        auth_source="auth_db", description="列表认证库", timezone="Asia/Shanghai",
    ))
    await db.flush()
    client = await make_client(role="super_admin", user_id=1)

    resp = await client.get(f"/api/namespaces/{ns.id}/datasources")

    assert resp.status_code == 200, resp.text
    item = resp.json()[0]
    assert item["auth_source"] == "auth_db"
    assert "password" not in item
