"""术语刷新 × 命名空间级模型配置 回归测试.

故障: Chat 模型绑定在 namespace 下 (无全局模型) 时, 「重新提取术语」报
"无激活的 Chat 模型配置" — refresh_namespace_terminology 调 extract_terms
未传 namespace_id, 抽词/归并两步的 LLM 调用只查全局槽.
"""
from __future__ import annotations

import pytest

from app.knowledge import terminology_extractor, terminology_refresher
from app.knowledge.terminology_extractor import CanonicalLite

NS_ID = 4101
LLM_TERMS_JSON = (
    '{"terms": [{"term": "订单", "synonyms": ["order"], '
    '"source_canonical_ids": [1]}]}'
)


@pytest.fixture
def namespace_scoped_model(monkeypatch: pytest.MonkeyPatch):
    """模拟"只有命名空间级 Chat 配置"的进程状态: 非 NS_ID 的调用一律视为无模型.

    chat_completion 被替换为与真实入口同等语义的桩:
    namespace_id 命中 → 返回合法 JSON; 否则 → 抛与生产相同的错误.
    """
    async def _canonicals(db, ns_id):
        return [CanonicalLite(
            canonical_id=1, collection="orders", database="shop",
            identity_key="shop.orders", description="订单主表", purpose_detail="",
        )]

    def _chat_completion(*, messages, namespace_id=None, **kwargs):
        if namespace_id != NS_ID:
            raise RuntimeError("无激活的 Chat 模型配置")
        return LLM_TERMS_JSON

    async def _upsert(ns_id, term):
        return "inserted"

    monkeypatch.setattr(terminology_refresher, "_load_canonicals", _canonicals)
    monkeypatch.setattr(terminology_extractor, "chat_completion", _chat_completion)
    monkeypatch.setattr(terminology_refresher, "_upsert_terminology_ke", _upsert)


@pytest.mark.asyncio
async def test_refresh_uses_namespace_scoped_chat_model(
    async_session, namespace_scoped_model,
):
    """模型仅绑定在 namespace 下时, 术语刷新 SHALL 正常抽词并写入."""
    report = await terminology_refresher.refresh_namespace_terminology(async_session, NS_ID)

    assert report.merged == ["订单"]
    assert report.failed_batches == []
