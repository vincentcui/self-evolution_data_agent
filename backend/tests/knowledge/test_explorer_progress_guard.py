"""Explorer 进度守卫: 重复调用缓存与标注、无进展计数、轮数天花板、收口及失败路径、回放夹具."""
from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from app.config import Settings, settings
from app.engine.llm import ToolCall, ToolUseResponse
from app.knowledge.skeleton._base import Module, Skeleton
from app.knowledge.skeleton.explorer import REPEAT_NOTE, explore_repo

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "explorer_progress"
FINAL_JSON = json.dumps({
    "focus_files": ["src/Order.java"], "focus_classes": ["Order"],
    "reasoning": "found the order entity",
})


def _tools(*tcs: ToolCall) -> ToolUseResponse:
    return ToolUseResponse(text="", tool_calls=list(tcs), stop_reason="tool_use")


def _text(text: str) -> ToolUseResponse:
    return ToolUseResponse(text=text, tool_calls=[], stop_reason="end_turn")


_TOOL_KEY = {"list_dir": "path", "read_file": "path", "grep": "pattern", "find_files": "glob"}


def _replay(name: str) -> list[ToolUseResponse]:
    fixture = json.loads((FIXTURES / name).read_text())
    responses = []
    for i, row in enumerate(fixture["rounds"]):
        calls = [ToolCall(id=f"r{i}c{j}", name=fixture["tools"][t],
                          input={_TOOL_KEY[fixture["tools"][t]]: str(n)})
                 for j, (t, n) in enumerate(row)]
        responses.append(_tools(*calls))
    return responses


def _fresh_calls(count: int) -> list[ToolUseResponse]:
    return [_tools(ToolCall(id=f"c{i}", name="list_dir", input={"path": f"dir{i}"}))
            for i in range(count)]


@pytest.fixture
def ecommerce_skeleton() -> Skeleton:
    """小型电商骨架: 含实体类、服务类、DTO 类."""
    return Skeleton(
        modules=[
            Module(
                name="com/shop/order",
                files=[
                    "src/main/java/com/shop/order/Order.java",
                    "src/main/java/com/shop/order/OrderService.java",
                ],
                classes=["Order", "OrderService"],
            ),
            Module(
                name="com/shop/customer",
                files=["src/main/java/com/shop/customer/Customer.java"],
                classes=["Customer"],
            ),
            Module(
                name="com/shop/product",
                files=["src/main/java/com/shop/product/Product.java"],
                classes=["Product"],
            ),
        ],
        class_index={
            "Order": "src/main/java/com/shop/order/Order.java",
            "OrderService": "src/main/java/com/shop/order/OrderService.java",
            "Customer": "src/main/java/com/shop/customer/Customer.java",
            "Product": "src/main/java/com/shop/product/Product.java",
        },
    )


@pytest.fixture
def tool_mocks() -> Iterator[dict[str, MagicMock]]:
    ok_result = {"status": "ok", "dirs": ["src"], "files": []}
    mocks = {name: MagicMock(return_value=ok_result)
             for name in ("list_dir", "read_file", "grep", "find_files")}
    with patch.multiple("app.knowledge.skeleton.explorer", **mocks):
        yield mocks


@pytest.mark.asyncio
async def test_repeated_call_executes_once_and_is_flagged(ecommerce_skeleton, tool_mocks):
    call = ToolCall(id="tc_1", name="list_dir", input={"path": "src"})
    responses = [_tools(call), _tools(call), _text(FINAL_JSON)]
    with patch("app.knowledge.skeleton.explorer.chat_completion_with_tools",
               new_callable=AsyncMock, side_effect=responses) as mock_llm:
        result = await explore_repo(repo_path="/tmp/shop", skeleton=ecommerce_skeleton)

    assert tool_mocks["list_dir"].call_count == 1
    assert mock_llm.call_count == 3
    second_round = mock_llm.call_args_list[1].kwargs["messages"][-1]["content"]
    assert REPEAT_NOTE in second_round
    assert result.status == "ok"


@pytest.mark.asyncio
async def test_repeated_unknown_tool_gets_note(ecommerce_skeleton, tool_mocks):
    call = ToolCall(id="tc_1", name="no_such_tool", input={"path": "src"})
    responses = [_tools(call), _tools(call), _text(FINAL_JSON)]
    with patch("app.knowledge.skeleton.explorer.chat_completion_with_tools",
               new_callable=AsyncMock, side_effect=responses) as mock_llm:
        result = await explore_repo(repo_path="/tmp/shop", skeleton=ecommerce_skeleton)

    second_round = mock_llm.call_args_list[1].kwargs["messages"][-1]["content"]
    assert "UNKNOWN_TOOL" in second_round
    assert REPEAT_NOTE in second_round
    assert result.status == "ok"


@pytest.mark.asyncio
async def test_repeat_note_survives_large_cached_result(ecommerce_skeleton, tool_mocks):
    tool_mocks["read_file"].return_value = {"status": "ok", "content": "x" * 9000}
    call = ToolCall(id="tc_1", name="read_file", input={"path": "src/Order.java"})
    responses = [_tools(call), _tools(call), _text(FINAL_JSON)]
    with patch("app.knowledge.skeleton.explorer.chat_completion_with_tools",
               new_callable=AsyncMock, side_effect=responses) as mock_llm:
        result = await explore_repo(repo_path="/tmp/shop", skeleton=ecommerce_skeleton)

    tool_messages = [
        m["content"] for m in mock_llm.call_args_list[-1].kwargs["messages"]
        if m["role"] == "tool"
    ]
    assert tool_mocks["read_file"].call_count == 1
    assert len(tool_messages) == 2
    assert REPEAT_NOTE not in tool_messages[0]
    assert REPEAT_NOTE in tool_messages[1]
    assert result.status == "ok"


@pytest.mark.asyncio
async def test_loop_sequence_wraps_up_after_stale_threshold(ecommerce_skeleton, tool_mocks):
    responses = [*_replay("explorer_calls_loop.json"), _text(FINAL_JSON)]
    with patch("app.knowledge.skeleton.explorer.chat_completion_with_tools",
               new_callable=AsyncMock, side_effect=responses) as mock_llm:
        result = await explore_repo(repo_path="/tmp/shop", skeleton=ecommerce_skeleton)

    assert mock_llm.call_count == 87
    assert mock_llm.call_args_list[-1].kwargs["tools"] == []
    assert mock_llm.call_args_list[-1].kwargs["thinking"] is False
    assert result.focus_files == ["src/Order.java"]
    assert result.reasoning == "stale_rounds — found the order entity"
    assert sum(m.call_count for m in tool_mocks.values()) == 75


@pytest.mark.asyncio
async def test_productive_sequence_completes_without_wrap_up(ecommerce_skeleton, tool_mocks):
    responses = [*_replay("explorer_calls_productive.json"), _text(FINAL_JSON)]
    with patch("app.knowledge.skeleton.explorer.chat_completion_with_tools",
               new_callable=AsyncMock, side_effect=responses) as mock_llm:
        result = await explore_repo(repo_path="/tmp/shop", skeleton=ecommerce_skeleton)

    assert mock_llm.call_count == 398
    assert all(c.kwargs["tools"] for c in mock_llm.call_args_list)
    assert result.status == "ok"
    assert result.reasoning == "found the order entity"


@pytest.mark.asyncio
async def test_stale_counter_resets_on_new_call(
        ecommerce_skeleton, tool_mocks, monkeypatch):
    monkeypatch.setattr(settings, "agentic_extract_explorer_stale_rounds", 5)
    a = ToolCall(id="a", name="list_dir", input={"path": "a"})
    b = ToolCall(id="b", name="list_dir", input={"path": "b"})
    c = ToolCall(id="c", name="list_dir", input={"path": "c"})
    stale_run = [_tools(a), _tools(b), _tools(a), _tools(b)]
    responses = [_tools(a), _tools(b), *stale_run, _tools(c), *stale_run, _text(FINAL_JSON)]
    with patch("app.knowledge.skeleton.explorer.chat_completion_with_tools",
               new_callable=AsyncMock, side_effect=responses) as mock_llm:
        result = await explore_repo(repo_path="/tmp/shop", skeleton=ecommerce_skeleton)

    assert mock_llm.call_count == 12
    assert result.reasoning == "found the order entity"


@pytest.mark.asyncio
async def test_stale_threshold_comes_from_settings(ecommerce_skeleton, tool_mocks, monkeypatch):
    monkeypatch.setattr(settings, "agentic_extract_explorer_stale_rounds", 3)
    a = ToolCall(id="a", name="list_dir", input={"path": "a"})
    b = ToolCall(id="b", name="list_dir", input={"path": "b"})
    responses = [*map(_tools, (a, b, a, b, a)), _text(FINAL_JSON)]
    with patch("app.knowledge.skeleton.explorer.chat_completion_with_tools",
               new_callable=AsyncMock, side_effect=responses) as mock_llm:
        result = await explore_repo(repo_path="/tmp/shop", skeleton=ecommerce_skeleton)

    assert mock_llm.call_count == 6
    assert result.reasoning == "stale_rounds — found the order entity"


@pytest.mark.asyncio
async def test_mixed_round_counts_as_progress(ecommerce_skeleton, tool_mocks, monkeypatch):
    monkeypatch.setattr(settings, "agentic_extract_explorer_stale_rounds", 2)
    a = ToolCall(id="a", name="list_dir", input={"path": "a"})
    b = ToolCall(id="b", name="list_dir", input={"path": "b"})
    responses = [_tools(a), _tools(a), _tools(a, b), _text(FINAL_JSON)]
    with patch("app.knowledge.skeleton.explorer.chat_completion_with_tools",
               new_callable=AsyncMock, side_effect=responses):
        result = await explore_repo(repo_path="/tmp/shop", skeleton=ecommerce_skeleton)

    assert result.reasoning == "found the order entity"
    assert tool_mocks["list_dir"].call_count == 2


@pytest.mark.asyncio
async def test_max_rounds_wraps_up_when_every_call_is_new(
        ecommerce_skeleton, tool_mocks, monkeypatch):
    monkeypatch.setattr(settings, "agentic_extract_explorer_max_rounds", 12)
    responses = [*_fresh_calls(12), _text(FINAL_JSON)]
    with patch("app.knowledge.skeleton.explorer.chat_completion_with_tools",
               new_callable=AsyncMock, side_effect=responses) as mock_llm:
        result = await explore_repo(repo_path="/tmp/shop", skeleton=ecommerce_skeleton)

    assert mock_llm.call_count == 13
    assert mock_llm.call_args_list[-1].kwargs["tools"] == []
    assert mock_llm.call_args_list[-1].kwargs["thinking"] is False
    assert tool_mocks["list_dir"].call_count == 12
    assert result.reasoning == "max_rounds — found the order entity"


@pytest.mark.parametrize("failure", ["raises", "empty_text"])
@pytest.mark.asyncio
async def test_wrap_up_failure_returns_empty_partial(
        ecommerce_skeleton, tool_mocks, monkeypatch, failure):
    monkeypatch.setattr(settings, "agentic_extract_explorer_max_rounds", 2)
    last = RuntimeError("llm down") if failure == "raises" else _text("  ")
    responses = [*_fresh_calls(2), last]
    with patch("app.knowledge.skeleton.explorer.chat_completion_with_tools",
               new_callable=AsyncMock, side_effect=responses):
        result = await explore_repo(repo_path="/tmp/shop", skeleton=ecommerce_skeleton)

    assert result.status == "partial"
    assert result.focus_files == []
    assert result.reasoning == "max_rounds"


@pytest.mark.asyncio
async def test_wrap_up_unparseable_output_keeps_reason(ecommerce_skeleton, tool_mocks, monkeypatch):
    monkeypatch.setattr(settings, "agentic_extract_explorer_max_rounds", 1)
    responses = [*_fresh_calls(1), _text("not json at all")]
    with patch("app.knowledge.skeleton.explorer.chat_completion_with_tools",
               new_callable=AsyncMock, side_effect=responses):
        result = await explore_repo(repo_path="/tmp/shop", skeleton=ecommerce_skeleton)

    assert result.status == "partial"
    assert result.reasoning == "max_rounds — parse_failed"


@pytest.mark.parametrize(
    "field",
    ["agentic_extract_explorer_stale_rounds", "agentic_extract_explorer_max_rounds"],
)
def test_explorer_settings_lower_bound_is_one(field):
    assert getattr(Settings(**{field: 1}), field) == 1
    with pytest.raises(ValidationError):
        Settings(**{field: 0})
