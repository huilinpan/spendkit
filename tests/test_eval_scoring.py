"""评测打分逻辑测试（不需要调模型）。"""

from __future__ import annotations

import pytest

from eval.run_eval import arg_match, load_intents, score, summarize


def _intent(tool, args=None, iid="I00", text="t"):
    return {"id": iid, "text": text, "tool": tool, "args": args or {}}


# ---------------------------------------------------------------- 数据


def test_intents_file_is_wellformed() -> None:
    intents = load_intents()
    assert len(intents) == 50
    assert len({i["id"] for i in intents}) == 50
    tools = {i["tool"] for i in intents}
    assert None in tools
    assert len([t for t in tools if t]) == 6


def test_negative_intents_exist() -> None:
    intents = load_intents()
    negatives = [i for i in intents if i["tool"] is None]
    assert len(negatives) >= 5


# ---------------------------------------------------------------- 参数匹配


@pytest.mark.parametrize(
    "expected,actual,ok",
    [
        ("3.2", "3.2", True),
        ("3.2", "3.2条", True),
        ("3.2", "3.3", False),
        ("住宿", "住宿标准", True),
        ("住宿", "交通", False),
        ("CASE-001", "CASE-001", True),
        ("CASE-001", "CASE-002", False),
    ],
)
def test_arg_match(expected: str, actual: str, ok: bool) -> None:
    assert arg_match(expected, actual) is ok


def test_missing_arg_fails() -> None:
    assert arg_match("CASE-001", None) is False


# ---------------------------------------------------------------- 打分


def test_correct_tool_and_args() -> None:
    o = score(_intent("match_three_way", {"case_id": "CASE-001"}), ("match_three_way", {"case_id": "CASE-001"}))
    assert o.tool_ok and o.args_ok


def test_wrong_tool_makes_args_fail_too() -> None:
    o = score(_intent("match_three_way", {"case_id": "CASE-001"}), ("cite_clause", {"case_id": "CASE-001"}))
    assert not o.tool_ok
    assert not o.args_ok


def test_negative_correct_when_no_tool() -> None:
    o = score(_intent(None), (None, {}))
    assert o.tool_ok and o.args_ok


def test_negative_false_positive() -> None:
    o = score(_intent(None), ("lookup_policy", {"query": "你好"}))
    assert not o.tool_ok


def test_extra_args_ignored() -> None:
    o = score(_intent("check_budget", {"cost_center": "CC-IT-001"}), ("check_budget", {"cost_center": "CC-IT-001", "amount": "1"}))
    assert o.args_ok


# ---------------------------------------------------------------- 汇总


def test_summarize_counts() -> None:
    outs = [
        score(_intent("a", {}, "1"), ("a", {})),
        score(_intent("a", {}, "2"), ("b", {})),
        score(_intent(None, {}, "3"), (None, {})),
        score(_intent(None, {}, "4"), ("a", {})),
    ]
    s = summarize(outs)
    assert s["total"] == 4
    assert s["tool_accuracy"] == 0.5
    assert s["negative_fp"] == 1
    assert s["negative_total"] == 2
