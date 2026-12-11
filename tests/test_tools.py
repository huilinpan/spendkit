"""工具行为测试：金额归一、判定、预算、查验、制度检索。"""

from __future__ import annotations

from decimal import Decimal

import pytest

from spendkit.domain import CASES
from spendkit.protocol import RPCError
from spendkit.tools import (
    normalize_money,
    tool_check_budget,
    tool_cite_clause,
    tool_lookup_policy,
    tool_match_three_way,
    tool_normalize_money,
    tool_verify_invoice,
)


# ---------------------------------------------------------------- 金额归一


@pytest.mark.parametrize(
    "text,expected",
    [
        ("¥1,200.00", "1200.00"),
        ("1,200元", "1200.00"),
        ("1200", "1200.00"),
        ("１２３４", "1234.00"),  # 全角
        ("1.2万元", "12000.00"),
        ("壹万贰仟元整", "12000.00"),
        ("贰仟叁佰肆拾伍元陆角柒分", "2345.67"),
        ("人民币 3,000.50 元", "3000.50"),
    ],
)
def test_normalize_money(text: str, expected: str) -> None:
    assert normalize_money(text) == Decimal(expected)


def test_normalize_money_rejects_garbage() -> None:
    with pytest.raises(ValueError):
        normalize_money("不知道多少钱")
    with pytest.raises(ValueError):
        normalize_money("")


def test_normalize_money_tool_wraps_error_as_rpc() -> None:
    with pytest.raises(RPCError) as exc:
        tool_normalize_money("不是金额")
    assert exc.value.code == -32602


# ---------------------------------------------------------------- 判定


def test_clean_case_passes() -> None:
    data = tool_match_three_way("CASE-001")
    assert data["can_pay"] is True
    assert data["disposition"] == "pass"
    assert data["findings"] == []


def test_messy_case_flags_six_issues() -> None:
    data = tool_match_three_way("CASE-002")
    codes = {f["code"] for f in data["findings"]}
    assert data["can_pay"] is False
    assert data["disposition"] == "reject"  # 重复付款优先级最高
    assert codes == {
        "supplier_mismatch",
        "tax_rate_mismatch",
        "qty_mismatch",
        "over_invoice_amount",
        "duplicate_payment",
        "payee_mismatch",
    }


def test_unknown_case_raises_rpc_with_available() -> None:
    with pytest.raises(RPCError) as exc:
        tool_match_three_way("NOPE")
    assert exc.value.code == -32002
    assert "available" in exc.value.data


def test_cite_clause_returns_page() -> None:
    data = tool_cite_clause("CASE-001", "5.1")
    assert data["page"] == 7
    assert "验收" in data["text"]


def test_cite_unknown_clause_lists_available() -> None:
    with pytest.raises(RPCError) as exc:
        tool_cite_clause("CASE-001", "9.9")
    assert exc.value.data["available_clauses"] == ["3.2", "5.1"]


# ---------------------------------------------------------------- 预算与查验


def test_budget_sufficient_and_insufficient() -> None:
    ok = tool_check_budget("CC-IT-001", "1,000元")
    assert ok["sufficient"] is True
    bad = tool_check_budget("CC-IT-001", "500000")
    assert bad["sufficient"] is False


def test_budget_unknown_cost_center() -> None:
    with pytest.raises(RPCError):
        tool_check_budget("CC-NOPE")


def test_verify_invoice_statuses() -> None:
    assert tool_verify_invoice("INV-2026-0007")["status"] == "valid"
    assert tool_verify_invoice("INV-0000-0000")["status"] == "voided"
    with pytest.raises(RPCError):
        tool_verify_invoice("INV-XXXX")


# ---------------------------------------------------------------- 制度检索


def test_lookup_policy_hits() -> None:
    data = tool_lookup_policy("住宿 标准")
    assert data["hits"]
    assert data["hits"][0]["policy_id"] == "travel"


def test_lookup_policy_miss_returns_empty_not_error() -> None:
    data = tool_lookup_policy("火星 基地")
    assert data["hits"] == []
    assert data["total"] == 0


def test_cases_are_isolated() -> None:
    """两次调用不能互相污染（工具必须无副作用）。"""
    before = tool_match_three_way("CASE-002")["findings"]
    tool_match_three_way("CASE-001")
    after = tool_match_three_way("CASE-002")["findings"]
    assert before == after
    assert set(CASES) == {"CASE-001", "CASE-002"}
