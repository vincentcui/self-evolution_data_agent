"""
_discover_language_configs 容错测试.

覆盖: 某语言 grammar 未预置在本地缓存时跳过该语言, 其他语言保留, 不崩模块.
这是单语言 grammar 缺失不该击穿整个 skeleton 模块的防御性契约.
"""
from unittest.mock import patch

from tree_sitter_language_pack import LanguageNotFoundError

from app.knowledge.skeleton._base import _discover_language_configs

_GET_LANGUAGE = "tree_sitter_language_pack.get_language_cache_only"


def test_uncached_grammar_skips_language_not_crash():
    """某语言 grammar 未缓存 (LanguageNotFoundError) → 跳过该语言, 其他语言保留, 不抛异常."""

    def fake_get_language(lang):
        if lang == "c_sharp":
            raise LanguageNotFoundError("mock: c_sharp not in local cache")
        return object()  # 其他语言返回假 language (通过验证)

    with patch(_GET_LANGUAGE, side_effect=fake_get_language):
        configs = _discover_language_configs()

    assert "csharp" not in configs      # c_sharp 未缓存 → 跳过
    assert "java" in configs            # 其他语言保留
    assert "python" in configs


def test_all_languages_load_when_grammar_cached():
    """所有 grammar 已缓存时正常加载 (不跳过, 数量符合预期)."""
    with patch(_GET_LANGUAGE, return_value=object()):
        configs = _discover_language_configs()

    assert len(configs) >= 10
    assert "csharp" in configs


def test_real_environment_never_crashes():
    """真实环境: 无论本机缓存缺哪个语言, 模块都不该崩, 且主流语言必在."""
    configs = _discover_language_configs()  # 不应抛任何异常

    assert "java" in configs
    assert "python" in configs
