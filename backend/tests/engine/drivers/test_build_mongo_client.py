"""build_mongo_client 单一构造点 — 关键字参数 / 多节点 host / auth_source 透传."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.config import settings
from app.engine.drivers.mongo import MongoDriver, build_mongo_client
from app.models import DataSource

# ════════════════════════════════════════════
#  Helper: 瞬态 DS + client 录制替身
# ════════════════════════════════════════════

def _ds(**overrides: Any) -> DataSource:
    """瞬态 mongodb DataSource. 显式给 auth_source: ORM default 只在 INSERT 生效."""
    fields: dict[str, Any] = {
        "id": None,
        "namespace_id": 0,
        "db_type": "mongodb",
        "host": "mongo-a.internal",
        "port": 27017,
        "database": "orders_db",
        "username": "ro_user",
        "password": "p",
        "auth_source": "admin",
    }
    fields.update(overrides)
    return DataSource(**fields)


# URI 拼接会截断的字符组合: 关键字传参必须原样透传
_SPECIAL_CHARS = "p@ss:w/rd%"

class _FakeDb:
    """motor db 替身: ping/buildInfo 都 ok, 集合清单为空."""

    async def command(self, _cmd: str) -> dict:
        return {"ok": 1}

    async def list_collection_names(self) -> list:
        return []


class _Rec:
    """AsyncIOMotorClient 录制替身: 记录构造实参, 零网络."""

    instances: list[_Rec] = []

    def __init__(self, *args: Any, **kw: Any) -> None:
        self.args = args
        self.kw = kw
        _Rec.instances.append(self)

    def __getitem__(self, _key: str) -> _FakeDb:
        return _FakeDb()

    @property
    def admin(self) -> _FakeDb:
        return _FakeDb()

    def close(self) -> None:
        pass


@pytest.fixture(autouse=True)
def _reset_recorder():
    _Rec.instances.clear()
    yield
    _Rec.instances.clear()


# ════════════════════════════════════════════
#  构造点
# ════════════════════════════════════════════

def test_build_passes_host_verbatim_and_credentials_as_kwargs(monkeypatch):
    """host 原样透传 (多节点含端口), 凭据/authSource/选项全走关键字, 无位置参数."""
    monkeypatch.setattr("app.engine.drivers.mongo.AsyncIOMotorClient", _Rec)
    ds = _ds(
        host="mongo-a.internal:27017,mongo-b.internal:27018",
        port=27017,
        username="ro_user",
        password=_SPECIAL_CHARS,
        auth_source="auth_db",
    )

    build_mongo_client(ds, maxPoolSize=7)

    (rec,) = _Rec.instances
    assert rec.args == ()
    assert rec.kw == {
        "host": "mongo-a.internal:27017,mongo-b.internal:27018",
        "port": 27017,
        "username": "ro_user",
        "password": _SPECIAL_CHARS,
        "authSource": "auth_db",
        "maxPoolSize": 7,
    }


def test_build_resolves_replica_set_seeds():
    """真 motor: 逗号分隔 host + 节点级端口 → 全部 seed 正确解析 (connect=False 不连网)."""
    ds = _ds(
        host="mongo-a.internal,mongo-b.internal:27018",
        port=27017,
        password=_SPECIAL_CHARS,
    )

    client = build_mongo_client(ds, connect=False)
    try:
        seeds = set(client.delegate.topology_description.server_descriptions())
    finally:
        client.close()

    assert seeds == {("mongo-a.internal", 27017), ("mongo-b.internal", 27018)}


def test_build_anonymous_ok():
    """空账号密码 → pymongo 不建凭据, 构造不抛异常."""
    ds = _ds(username="", password="", auth_source="admin")

    client = build_mongo_client(ds, connect=False)
    client.close()


# ════════════════════════════════════════════
#  四个调用点收敛
# ════════════════════════════════════════════

def test_get_client_caches_with_pool_size_no_selection_timeout(monkeypatch):
    """查询客户端: 按 ds.id 缓存只建一次; 只带 maxPoolSize, 不设 server selection 超时."""
    monkeypatch.setattr("app.engine.drivers.mongo.AsyncIOMotorClient", _Rec)
    ds = _ds(id=1, database="orders_db", auth_source="auth_db")
    driver = MongoDriver()

    first = driver._get_client(ds)
    second = driver._get_client(ds)

    assert first is second
    assert len(_Rec.instances) == 1
    kw = _Rec.instances[0].kw
    assert kw["authSource"] == "auth_db"
    assert kw["maxPoolSize"] == settings.mongo_pool_max_size
    assert "serverSelectionTimeoutMS" not in kw


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["probe_connectivity", "fetch_db_profile"])
async def test_one_shot_clients_use_auth_source_and_connect_timeout(method, monkeypatch):
    """一次性客户端 (探测/画像): authSource 透传 + 显式 server selection 超时."""
    monkeypatch.setattr("app.engine.drivers.mongo.AsyncIOMotorClient", _Rec)
    ds = _ds(id=None, auth_source="auth_db")

    await getattr(MongoDriver(), method)(ds)

    (rec,) = _Rec.instances
    assert rec.kw["authSource"] == "auth_db"
    assert rec.kw["serverSelectionTimeoutMS"] == settings.mongo_connect_timeout_ms


def test_mongo_client_single_construction_point():
    """全 app 只有 driver 层一处 AsyncIOMotorClient( 调用; 无 URI 拼装残留."""
    app_dir = Path(__file__).resolve().parents[3] / "app"
    texts = {
        path.relative_to(app_dir).as_posix(): path.read_text(encoding="utf-8")
        for path in app_dir.rglob("*.py")
    }

    ctor_files = [name for name, text in texts.items() if "AsyncIOMotorClient(" in text]
    assert ctor_files == ["engine/drivers/mongo.py"]
    assert sum(text.count("AsyncIOMotorClient(") for text in texts.values()) == 1
    assert sum(text.count("mongodb://") for text in texts.values()) == 0
    assert sum(text.count("build_mongo_uri") for text in texts.values()) == 0
