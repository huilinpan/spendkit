"""工具目录：schema、描述、资源、提示词。

**描述有两份**，这是整个项目最重要的设计：
    v1  教科书式名词解释（"三方匹配工具"）
    v2  场景 + 何时不要用 + 输出形态 + 失败行为

`build_registry(version="v1"|"v2")` 可切换，评测脚本对同一批意图各跑一遍，
得出"工具描述改写使选择准确率从 X 提升到 Y"——这是本项目唯一的数字，也是
面试里最能说明"工具描述是产品的一部分"的证据。
"""

from __future__ import annotations

import json
from typing import Any

from .domain import CASES, POLICIES, match
from .registry import PromptSpec, Registry, ResourceSpec, ToolSpec
from .tools import (
    tool_check_budget,
    tool_cite_clause,
    tool_lookup_policy,
    tool_match_three_way,
    tool_normalize_money,
    tool_verify_invoice,
)

# ---------------------------------------------------------------- v0：不写描述（空白基线）

DESCRIPTIONS_V0: dict[str, str] = {
    "match_three_way": "",
    "cite_clause": "",
    "lookup_policy": "",
    "check_budget": "",
    "verify_invoice": "",
    "normalize_money": "",
}


# ---------------------------------------------------------------- v1：名词解释


DESCRIPTIONS_V1: dict[str, str] = {
    "match_three_way": "三方匹配工具，用于匹配订单、收货单和发票。",
    "cite_clause": "条款引用工具，用于查询合同条款。",
    "lookup_policy": "制度检索工具，用于查询公司制度。",
    "check_budget": "预算查询工具，用于查询成本中心预算。",
    "verify_invoice": "发票查验工具，用于验证发票真伪。",
    "normalize_money": "金额归一化工具，把金额转成数字。",
}


# ---------------------------------------------------------------- v2：使用说明


DESCRIPTIONS_V2: dict[str, str] = {
    "match_three_way": (
        "对一套已存在的单据（合同/订单/收货/发票/付款申请）做 7 项一致性判定，"
        "返回能否付款、处置建议、以及每一条问题的字段与期望/实际值。\n"
        "**什么时候用**：需要判断'这笔款能不能付'、'哪里对不上'时，作为第一步调用。\n"
        "**什么时候不要用**：\n"
        "- 只想知道某一条合同条款写的是什么 → 用 cite_clause（更快、更精确）\n"
        "- 想查制度里的限额规定 → 用 lookup_policy\n"
        "- 只校验一张发票本身真伪 → 用 verify_invoice\n"
        "**输入**：必须给出 case_id（形如 CASE-001），不确定时先读资源 spendkit://cases 列表。\n"
        "**输出**：JSON，含 can_pay(bool)、disposition(pass/manual/reject)、findings 数组。\n"
        "findings 为空即全部通过。失败时返回 isError 并列出可用 case_id。"
    ),
    "cite_clause": (
        "按条款号取合同条款原文，并附页码，用于给结论提供可点击的依据。\n"
        "**什么时候用**：已经知道要引用哪一条（如 3.2 付款方式、5.1 验收），"
        "或需要把结论落到'第几页第几条'时。\n"
        "**什么时候不要用**：还不知道该查哪条 → 先调用 match_three_way 拿到问题清单，"
        "它会告诉你该看哪类条款；想查制度而非合同 → 用 lookup_policy。\n"
        "**输入**：case_id + clause_no（字符串，如 \"3.2\"）。\n"
        "**输出**：条款标题、原文、页码、类型（payment/acceptance）。"
        "条款号不存在时返回 isError 并列出该合同全部可用条款号。"
    ),
    "lookup_policy": (
        "在公司内部制度库里按关键词检索（差旅/招待/采购等），返回匹配的制度原文片段。\n"
        "**什么时候用**：需要判断某项花费是否符合公司规定（住宿上限、招待人均、采购审批线）。\n"
        "**什么时候不要用**：查的是某份具体合同的约定 → 用 cite_clause（合同优先于制度）。\n"
        "**输入**：query 为自然语言关键词（如「住宿 标准」），top_k 默认 2、最大 5。\n"
        "**输出**：命中列表，含 policy_id、标题、相关度分数、制度原文。"
        "无命中时返回空列表而不是报错——这代表制度未覆盖，应转人工。"
    ),
    "check_budget": (
        "查询某个成本中心的预算情况（总额/已用/冻结/剩余），可选传入本次申请金额判断是否够用。\n"
        "**什么时候用**：需要确认'这笔钱还有没有预算'，或需要解释为什么被预算卡住。\n"
        "**什么时候不要用**：判断单据之间是否一致 → 用 match_three_way；"
        "查制度里的审批线 → 用 lookup_policy。\n"
        "**输入**：cost_center（如 CC-IT-001）、amount 可选（支持「12,000元」这类写法）。\n"
        "**输出**：total/used/frozen/remaining 与 sufficient(bool)。"
        "成本中心不存在时返回 isError 并列出可用值。"
    ),
    "verify_invoice": (
        "按发票号到查验系统核对发票状态（有效/作废）与票面要素。\n"
        "**什么时候用**：需要确认这张发票本身是不是真的、有没有被作废。\n"
        "**什么时候不要用**：判断发票与订单金额是否一致 → 用 match_three_way（查验不管业务匹配）。\n"
        "**输入**：invoice_no（字符串，如 INV-2026-0007）。\n"
        "**输出**：status、seller、amount、issued_on、source。\n"
        "查无此票时返回 isError，并提示先核对号码。演示数据来自本地登记表，非真实税务接口。"
    ),
    "normalize_money": (
        "把各种写法的金额字符串归一成十进制数字，供后续计算或比对。\n"
        "**什么时候用**：从文本/票据里拿到「¥1,200.00」「1,200元」「壹万贰仟元整」「1.2万元」"
        "这类不一致写法，需要先转成数字时。\n"
        "**什么时候不要用**：金额已经是数字类型；或只是判断金额是否相等 → 直接比对即可。\n"
        "**输入**：text 为原始金额字符串。\n"
        "**输出**：amount（字符串形式的十进制数，两位小数）与 currency。"
        "无法解析时返回 isError，不会猜一个值。"
    ),
}


# ---------------------------------------------------------------- schema


def _schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


TOOL_SPECS: dict[str, dict[str, Any]] = {
    "match_three_way": {
        "title": "三方匹配判定",
        "handler": tool_match_three_way,
        "schema": _schema(
            {
                "case_id": {
                    "type": "string",
                    "description": "单据集合 ID，形如 CASE-001。不确定时先读资源 spendkit://cases",
                }
            },
            ["case_id"],
        ),
    },
    "cite_clause": {
        "title": "引用合同条款",
        "handler": tool_cite_clause,
        "schema": _schema(
            {
                "case_id": {"type": "string", "description": "单据集合 ID"},
                "clause_no": {"type": "string", "description": '条款号，如 "3.2"'},
            },
            ["case_id", "clause_no"],
        ),
    },
    "lookup_policy": {
        "title": "检索公司制度",
        "handler": tool_lookup_policy,
        "schema": _schema(
            {
                "query": {"type": "string", "description": "自然语言关键词，如「住宿 标准」"},
                "top_k": {"type": "integer", "description": "返回条数，默认 2，最大 5", "minimum": 1, "maximum": 5},
            },
            ["query"],
        ),
    },
    "check_budget": {
        "title": "查询预算",
        "handler": tool_check_budget,
        "schema": _schema(
            {
                "cost_center": {"type": "string", "description": "成本中心，如 CC-IT-001"},
                "amount": {"type": "string", "description": "可选，本次申请金额，支持「12,000元」写法"},
            },
            ["cost_center"],
        ),
    },
    "verify_invoice": {
        "title": "发票查验",
        "handler": tool_verify_invoice,
        "schema": _schema(
            {"invoice_no": {"type": "string", "description": "发票号码，如 INV-2026-0007"}},
            ["invoice_no"],
        ),
    },
    "normalize_money": {
        "title": "金额归一",
        "handler": tool_normalize_money,
        "schema": _schema(
            {"text": {"type": "string", "description": "原始金额字符串，如「壹万贰仟元整」"}},
            ["text"],
        ),
    },
}


# ---------------------------------------------------------------- 资源与提示词


def _load_case_resource(uri: str) -> str:
    case_id = uri.rsplit("/", 1)[-1]
    case = CASES.get(case_id)
    if case is None:
        raise KeyError(case_id)
    findings = [f.to_dict() for f in match(case)]
    payload = {
        "case_id": case.case_id,
        "as_of": str(case.as_of),
        "contract_no": case.contract.contract_no,
        "amount": str(case.contract.total.amount),
        "supplier": case.contract.supplier.name,
        "findings": findings,
        "can_pay": not any(f["severity"] == "block" for f in findings),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _load_contract_resource(uri: str) -> str:
    case_id = uri.rsplit("/", 1)[-1]
    case = CASES.get(case_id)
    if case is None:
        raise KeyError(case_id)
    lines = [f"# 合同 {case.contract.contract_no}（{case.contract.supplier.name}）", ""]
    for clause in case.contract.clauses:
        lines.append(f"## 第 {clause.no} 条 {clause.title}（第 {clause.page} 页）")
        lines.append(clause.text)
        lines.append("")
    return "\n".join(lines)


def _load_policy_resource(uri: str) -> str:
    pid = uri.rsplit("/", 1)[-1]
    policy = POLICIES[pid]
    return f"# {policy['title']}\n\n{policy['text']}"


def _build_prompt(case_id: str) -> str:
    return (
        f"请审核单据集合 {case_id}，判断这笔款能不能付。\n"
        "要求：\n"
        "1. 先用 match_three_way 拿到问题清单；\n"
        "2. 对每一条阻断项，用 cite_clause 或 lookup_policy 找到依据，并写出条款号/页码；\n"
        "3. 只使用工具返回的事实，不要推测金额或日期；\n"
        "4. 输出三段：结论、原因、建议。"
    )


def build_registry(version: str = "v2") -> Registry:
    """version ∈ {v0 无描述, v1 名词解释, v2 使用说明}；用于描述评测的三档对照。"""
    if version not in {"v0", "v1", "v2"}:
        raise ValueError("version 只能是 v0 / v1 / v2")
    descriptions = {"v0": DESCRIPTIONS_V0, "v1": DESCRIPTIONS_V1, "v2": DESCRIPTIONS_V2}[version]

    reg = Registry()
    for name, spec in TOOL_SPECS.items():
        reg.add_tool(
            ToolSpec(
                name=name,
                title=spec["title"],
                description=descriptions[name],
                input_schema=spec["schema"],
                handler=spec["handler"],
            )
        )

    reg.add_resource(
        ResourceSpec(
            uri_template="spendkit://cases/{case_id}",
            name="单据集合（含判定结果）",
            description="按 case_id 读取一套单据的摘要与当前判定结果，用于确认 case_id 是否正确",
            mime_type="application/json",
            loader=_load_case_resource,
        )
    )
    reg.add_resource(
        ResourceSpec(
            uri_template="spendkit://contracts/{case_id}",
            name="合同全文（按条款）",
            description="按 case_id 读取合同条款全文与页码，适合需要通读合同时",
            mime_type="text/markdown",
            loader=_load_contract_resource,
        )
    )
    reg.add_resource(
        ResourceSpec(
            uri_template="spendkit://policies/{policy_id}",
            name="制度原文",
            description="按 policy_id 读取一份公司制度全文（travel / entertain / purchase）",
            mime_type="text/markdown",
            loader=_load_policy_resource,
        )
    )

    reg.add_prompt(
        PromptSpec(
            name="review_document_set",
            description="审核一套单据的标准提示词：先匹配、再取证、最后出三段结论",
            arguments=({"name": "case_id", "description": "单据集合 ID", "required": True},),
            builder=_build_prompt,
        )
    )
    return reg
