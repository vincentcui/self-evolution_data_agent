"""query_stream 对话历史轮数 × 命名空间级模型配置 回归测试.

故障: Chat 模型绑定在 namespace 下 (无全局模型) 时, query_stream 经
registry.chat_config 只读全局槽 → 读不到 max_history_turns → 轮数静默回退
默认值, 而非该空间激活模型配置的值.
"""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from app.engine import history_loader
from app.engine.model_registry import registry
from app.models.namespace import Namespace

MAX_TURNS = 9


@pytest.fixture
def namespace_scoped_chat_config():
    """只保留命名空间级 Chat 槽, 清空全局槽; 用例结束恢复进程内注册表."""
    saved = dict(registry._chat_configs)
    registry.refresh_chat(None)  # 清全局槽
    yield lambda ns_id: registry.refresh_chat(
        {"model_name": "unit-chat", "max_history_turns": MAX_TURNS}, namespace_id=ns_id,
    )
    registry._chat_configs.clear()
    registry._chat_configs.update(saved)
    registry._chat_clients.clear()
    registry._chat_client_keys.clear()


@pytest.mark.asyncio
async def test_query_stream_reads_history_turns_from_namespace_chat_config(
    monkeypatch, db, make_client, namespace_scoped_chat_config,
):
    ns = Namespace(name="q-ns-model", slug="q-ns-model")
    db.add(ns)
    await db.flush()
    namespace_scoped_chat_config(ns.id)

    captured: dict = {}

    async def fake_build(dbarg, session_id, namespace_id, max_turns):
        captured["max_turns"] = max_turns
        return []

    async def fake_run(**kw):
        from app.engine.agent_loop import AgentResult
        return AgentResult(
            final_answer="ok", iterations=1, stop_reason="end_turn",
            tool_trace=[], usage_total={"input_tokens": 0, "output_tokens": 0},
        )

    monkeypatch.setattr(history_loader, "build_history_messages", fake_build)
    monkeypatch.setattr("app.api.query.run_agent_loop", fake_run)
    monkeypatch.setattr(
        "app.api.query._write_query_history", AsyncMock(return_value=42),
    )

    client = await make_client(role="super_admin", user_id=1)
    resp = await client.post("/api/query/stream", json={
        "namespace_id": ns.id, "question": "当前问题", "session_id": "sess-ns-model",
    })
    assert resp.status_code == 200, resp.text
    assert captured["max_turns"] == MAX_TURNS
