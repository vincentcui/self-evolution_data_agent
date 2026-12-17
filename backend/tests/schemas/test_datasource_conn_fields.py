"""数据源入参规范化: host 多节点清洗 + auth_source 默认值/上限 (pydantic 校验层).

两个入参模型 (建源 / probe) 共用同一组 annotated 类型, 规范化必须一致 —
driver 层直接信任落库值, 不做二次兜底.
"""
import pytest
from pydantic import ValidationError

from app.models.namespace import DEFAULT_MONGO_AUTH_SOURCE, MONGO_AUTH_SOURCE_MAX_LEN
from app.schemas import DataSourceCreate, DataSourceProbeIn

# ── 公共入参 ──────────────────────────────────────────────────────────────

_BASE = {
    "db_type": "mongodb",
    "host": "mongo-a.internal",
    "port": 27017,
    "database": "orders_db",
    "username": "ro_user",
    "password": "p",
}

# timezone 仅建源模型有 (probe 的时区是探测输出)
_CREATE_ONLY = {"timezone": "Asia/Shanghai"}


def _make(model, **overrides):
    kwargs = {**_BASE, **overrides}
    if model is DataSourceCreate:
        kwargs.update(_CREATE_ONLY)
    return model(**kwargs)


# ── host 规范化 ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("model", [DataSourceCreate, DataSourceProbeIn])
@pytest.mark.parametrize(("raw", "expected"), [
    ("a", "a"),
    ("a:27018", "a:27018"),
    (" a , b ,c ", "a,b,c"),
    ("a,b,", "a,b"),
    (",a", "a"),
])
def test_host_normalized(model, raw, expected):
    """逗号列表逐段 strip + 丢弃空段, 单 host 等价 strip."""
    assert _make(model, host=raw).host == expected


@pytest.mark.parametrize("model", [DataSourceCreate, DataSourceProbeIn])
@pytest.mark.parametrize("raw", ["", " , "])
def test_host_blank_rejected(model, raw):
    """全部段为空白 → 校验拒绝 (无任何可用节点)."""
    with pytest.raises(ValidationError):
        _make(model, host=raw)


# ── auth_source 默认值 / strip / 上限 ──────────────────────────────────────

@pytest.mark.parametrize("model", [DataSourceCreate, DataSourceProbeIn])
@pytest.mark.parametrize(("raw", "expected"), [
    (None, DEFAULT_MONGO_AUTH_SOURCE),          # 省略字段
    ("", DEFAULT_MONGO_AUTH_SOURCE),            # 空串
    ("  ", DEFAULT_MONGO_AUTH_SOURCE),          # 纯空白
    (" auth_db ", "auth_db"),                   # strip 后保留
])
def test_auth_source_default_and_strip(model, raw, expected):
    overrides = {} if raw is None else {"auth_source": raw}
    assert _make(model, **overrides).auth_source == expected


@pytest.mark.parametrize("model", [DataSourceCreate, DataSourceProbeIn])
def test_auth_source_too_long_rejected(model):
    """超过列宽 (100) → 校验拒绝, 不把超长值送到数据库层."""
    with pytest.raises(ValidationError):
        _make(model, auth_source="x" * (MONGO_AUTH_SOURCE_MAX_LEN + 1))
    # 边界: 恰好等于上限仍通过
    assert len(_make(model, auth_source="x" * MONGO_AUTH_SOURCE_MAX_LEN).auth_source) == (
        MONGO_AUTH_SOURCE_MAX_LEN
    )
