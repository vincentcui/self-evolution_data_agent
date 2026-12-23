"""chat_completion_with_tools 适配层: 工具列表为空时不向 provider 发送 tools 参数."""
from __future__ import annotations

from types import SimpleNamespace

import anthropic
import openai
import pytest

from app.engine import llm
from app.engine.model_registry import registry

_TOOL = {
    "name": "list_dir",
    "description": "list directory",
    "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}},
}


class _CapturedError(Exception):
    """哨兵异常: 记录 SDK 入参后中断, 无需伪造 provider 响应."""


def _record(sink: dict, **kwargs):
    sink.update(kwargs)
    raise _CapturedError()


def _openai_client(sink: dict):
    completions = SimpleNamespace(create=lambda **kw: _record(sink, **kw))
    return SimpleNamespace(chat=SimpleNamespace(completions=completions))


def _claude_client(sink: dict):
    messages = SimpleNamespace(create=lambda **kw: _record(sink, **kw))
    return SimpleNamespace(messages=messages)


_CFG = {
    "protocol": "openai",
    "model_name": "m",
    "api_key": "k",
    "base_url": "http://x",
    "temperature": 0.0,
    "max_tokens": 1024,
    "namespace_id": None,
}


async def _call(provider: str, tools: list[dict], sink: dict) -> None:
    cfg = {**_CFG, "protocol": provider}
    client = _openai_client(sink) if provider == "openai" else _claude_client(sink)
    getter = "_get_openai_client" if provider == "openai" else "_get_claude_client"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(registry, "resolve_chat_config", lambda namespace_id: cfg)
        mp.setattr(llm, getter, lambda cfg: client)
        with pytest.raises(_CapturedError):
            await llm.chat_completion_with_tools(
                messages=[{"role": "user", "content": "hi"}],
                tools=tools,
                provider=provider,
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["openai", "anthropic"])
async def test_empty_tools_omits_tools_param(provider):
    sink: dict = {}
    await _call(provider, [], sink)
    # NOT_GIVEN 是 SDK 的省略哨兵, 发请求时被剥离; 传空列表或 None 都会进入请求体
    sentinel = openai.NOT_GIVEN if provider == "openai" else anthropic.NOT_GIVEN
    assert sink.get("tools", sentinel) is sentinel


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["openai", "anthropic"])
async def test_non_empty_tools_sends_tools_param(provider):
    sink: dict = {}
    await _call(provider, [_TOOL], sink)
    assert sink["tools"]
