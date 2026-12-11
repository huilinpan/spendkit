"""六个只读工具。

设计原则（这几条就是"工具描述工程"的答案，评测见 docs/工具描述评测.md）：

1. **描述写"什么时候用"，不写"这是什么"** —— 模型选工具靠的是场景匹配；
2. **负例写进描述** —— "只有发票没有合同时不要用这个"比解释功能更有用；
3. **错误返回可读** —— 工具失败要告诉模型"下一步该干什么"；
4. **全部只读** —— 没有任何写操作，MCP annotations 也这么声明。
"""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal
from typing import Any

from .domain import BUDGETS, CASES, INVOICE_REGISTRY, POLICIES, Finding, Money, match, q2
from .protocol import RPCError, tool_result

D = Decimal

_CN_NUM = {
    "零": 0, "壹": 1, "贰": 2, "叁": 3, "肆": 4, "伍": 5, "陆": 6, "柒": 7, "捌": 8, "玖": 9,
    "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_CN_UNIT = {"拾": 10, "十": 10, "佰": 100, "百": 100, "仟": 1000, "千": 1000}


def _parse_cn(text: str) -> Decimal:
    """解析中文大写金额，如「壹万贰仟叁佰肆拾伍元陆角柒分」。"""
    integer_part = Decimal("0")
    section = Decimal("0")
    number = Decimal("0")
    fraction = Decimal("0")
    in_fraction = False

    for ch in text:
        if ch in _CN_NUM:
            number = D(_CN_NUM[ch])
        elif ch in _CN_UNIT:
            if number == 0:
                number = D("1")
            section += number * _CN_UNIT[ch]
            number = D("0")
        elif ch == "万":
            section += number
            integer_part += section * 10000
            section, number = D("0"), D("0")
        elif ch == "亿":
            section += number
            integer_part = (integer_part + section) * 100000000
            section, number = D("0"), D("0")
        elif ch in "元圆":
            section += number
            integer_part += section
            section, number = D("0"), D("0")
            in_fraction = True
        elif ch == "角" and in_fraction:
            fraction += number * D("0.1")
            number = D("0")
        elif ch == "分" and in_fraction:
            fraction += number * D("0.01")
            number = D("0")
    if not in_fraction:
        section += number
        integer_part += section
    return q2(integer_part + fraction)


def normalize_money(raw: str) -> Decimal:
    """把各种写法的金额归一成 Decimal。

    支持：¥1,200.00 / 1,200元 / １２３４（全角）/ 壹万贰仟元整 / 1.2万元。
    """
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("金额为空")
    # 全角数字/符号先归一（１２３４ → 1234，￥ → ¥）
    text = unicodedata.normalize("NFKC", raw.strip())
    if any(ch in text for ch in "壹贰叁肆伍陆柒捌玖拾佰仟万亿元角分圆"):
        if any(ch in text for ch in "壹贰叁肆伍陆柒捌玖"):
            return _parse_cn(text)

    # 万元 / 亿元 量级
    scale = D("1")
    if "亿元" in text or re.search(r"亿\s*$", text):
        scale = D("100000000")
    elif "万元" in text or re.search(r"万\s*$", text):
        scale = D("10000")

    cleaned = re.sub(r"[^0-9.]", "", text)
    if not cleaned:
        raise ValueError(f"无法从 {raw!r} 中提取数字")
    return q2(D(cleaned) * scale)


# ---------------------------------------------------------------- 工具实现


def tool_match_three_way(case_id: str) -> dict[str, Any]:
    case = CASES.get(case_id)
    if case is None:
        raise RPCError(-32002, f"未找到案件 {case_id}", {"available": sorted(CASES)})
    findings = match(case)
    blocking = [f for f in findings if f.severity == "block"]
    disposition = "pass" if not blocking else ("reject" if any(f.code == "duplicate_payment" for f in blocking) else "manual")
    return {
        "case_id": case_id,
        "can_pay": not blocking,
        "disposition": disposition,
        "findings": [f.to_dict() for f in findings],
        "checked": 7,
    }


def tool_cite_clause(case_id: str, clause_no: str) -> dict[str, Any]:
    case = CASES.get(case_id)
    if case is None:
        raise RPCError(-32002, f"未找到案件 {case_id}", {"available": sorted(CASES)})
    clause = case.contract.clause(clause_no)
    if clause is None:
        available = [c.no for c in case.contract.clauses]
        raise RPCError(-32002, f"{case_id} 没有条款 {clause_no}", {"available_clauses": available})
    return {
        "case_id": case_id,
        "clause_no": clause.no,
        "title": clause.title,
        "text": clause.text,
        "page": clause.page,
        "kind": clause.kind,
    }


def tool_lookup_policy(query: str, top_k: int = 2) -> dict[str, Any]:
    """关键词打分检索（演示用；生产可换向量检索，接口不变）。"""
    terms = [t for t in re.split(r"[\s,，。、]+", query) if t]
    scored: list[tuple[float, str, dict[str, str]]] = []
    for pid, policy in POLICIES.items():
        text = policy["title"] + policy["text"]
        hits = sum(text.count(t) for t in terms)
        if hits:
            scored.append((float(hits), pid, policy))
    scored.sort(reverse=True)
    top = scored[: max(1, min(top_k, 5))]
    return {
        "query": query,
        "hits": [
            {"policy_id": pid, "title": p["title"], "score": score, "text": p["text"]}
            for score, pid, p in top
        ],
        "total": len(top),
    }


def tool_check_budget(cost_center: str, amount: str | None = None) -> dict[str, Any]:
    budget = BUDGETS.get(cost_center)
    if budget is None:
        raise RPCError(-32002, f"未知成本中心 {cost_center}", {"available": sorted(BUDGETS)})
    total = D(budget["total"])
    used = D(budget["used"])
    frozen = D(budget["frozen"])
    remaining = q2(total - used - frozen)
    need = normalize_money(amount) if amount else None
    return {
        "cost_center": cost_center,
        "total": str(total),
        "used": str(used),
        "frozen": str(frozen),
        "remaining": str(remaining),
        "requested": str(need) if need is not None else None,
        "sufficient": (need is None or need <= remaining),
    }


def tool_verify_invoice(invoice_no: str) -> dict[str, Any]:
    record = INVOICE_REGISTRY.get(invoice_no)
    if record is None:
        raise RPCError(-32002, f"查验系统无此发票：{invoice_no}", {"hint": "请核对发票号码，或改用 cite_clause 查合同依据"})
    return {
        "invoice_no": invoice_no,
        "status": record["status"],
        "seller": record["seller"],
        "amount": record["amount"],
        "issued_on": record["issued_on"],
        "source": "mock-registry",
        "note": "演示数据；生产环境应接税务发票查验接口",
    }


def tool_normalize_money(text: str) -> dict[str, Any]:
    try:
        amount = normalize_money(text)
    except ValueError as exc:
        raise RPCError(-32602, f"无法解析金额：{exc}", {"input": text}) from exc
    return {"input": text, "amount": str(amount), "currency": "CNY"}


# ---------------------------------------------------------------- 工具表


def _finding_text(findings: list[Finding]) -> str:
    if not findings:
        return "11 项检查全部通过，可直接付款。"
    lines = [f"- [{f.severity}] {f.code}：{f.message}" for f in findings]
    return f"发现 {len(findings)} 项问题：\n" + "\n".join(lines)


__all__ = [
    "tool_match_three_way",
    "tool_cite_clause",
    "tool_lookup_policy",
    "tool_check_budget",
    "tool_verify_invoice",
    "tool_normalize_money",
    "normalize_money",
    "tool_result",
    "Money",
]
