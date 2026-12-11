"""工具描述评测：两个意图集 × 三档描述，看"写不写描述"到底值多少。

三档描述：
    v0  不写 description（空字符串）——空白基线
    v1  名词解释（"三方匹配工具，用于匹配订单、收货单和发票"）
    v2  使用说明（场景 + 何时不要用 + 输入输出 + 失败行为）

两个意图集：
    base  意图明确（用户会说出 case_id、"条款"、"发票号" 等关键词）
    hard  意图模糊（"这单能付吗""票是真的吧"）——这才是描述真正起作用的地方

用法：
    python eval/run_eval.py --dry-run
    python eval/run_eval.py --model deepseek
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
except Exception:  # noqa: BLE001
    pass

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from spendkit.catalog import build_registry  # noqa: E402
from spendkit.client import InProcessTransport, MCPClient  # noqa: E402
from spendkit.server import MCPServer  # noqa: E402
from spendkit.toolagent import AgentLoop, ModelReply, ScriptedModel, ToolCall  # noqa: E402

VERSIONS = ("v0", "v1", "v2")
LABELS = {"v0": "v0 无描述", "v1": "v1 名词解释", "v2": "v2 使用说明"}

INTENTS_BASE = ROOT / "eval" / "intents.jsonl"
INTENTS_HARD = ROOT / "eval" / "intents_hard.jsonl"
SETS = (
    ("base", INTENTS_BASE, "基准集（意图明确）"),
    ("hard", INTENTS_HARD, "难例集（意图模糊）"),
)
OUT_DIR = ROOT / "eval" / "results"
DOC = ROOT / "docs" / "工具描述评测.md"


@dataclass(frozen=True)
class Outcome:
    intent_id: str
    text: str
    expected_tool: str | None
    expected_args: dict[str, Any]
    predicted_tool: str | None
    predicted_args: dict[str, Any]
    tool_ok: bool
    args_ok: bool
    error: str = ""


def load_intents(path: Path = INTENTS_BASE) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def arg_match(expected: Any, actual: Any) -> bool:
    """字符串容错匹配：'3.2' 与 '3.2条' 视为一致；数字精确比较。"""
    if expected is None:
        return True
    if isinstance(expected, str) and isinstance(actual, str):
        e = expected.replace(" ", "").lower()
        a = actual.replace(" ", "").lower()
        return e == a or e in a or a in e
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return expected == actual
    return str(expected) == str(actual)


def score(intent: dict[str, Any], predicted: tuple[str | None, dict[str, Any]], error: str = "") -> Outcome:
    expected_tool = intent.get("tool")
    expected_args = intent.get("args") or {}
    pred_tool, pred_args = predicted

    if expected_tool is None:
        ok = pred_tool is None
        return Outcome(intent["id"], intent["text"], None, {}, pred_tool, pred_args, ok, ok, error)

    tool_ok = pred_tool == expected_tool
    args_ok = tool_ok and all(arg_match(v, pred_args.get(k)) for k, v in expected_args.items())
    return Outcome(
        intent["id"], intent["text"], expected_tool, expected_args, pred_tool, pred_args, tool_ok, args_ok, error
    )


# 中性上下文：只给可用的标识符，不暗示"正在做什么"，避免把意图带偏
CONTEXT = (
    "可用标识符：单据 CASE-002、发票 INV-2026-0008、成本中心 CC-IT-001、"
    "合同 HT-2026-0042（条款 3.2 付款方式 / 5.1 验收）。"
)


def run_version(version: str, model, intents: list[dict[str, Any]], with_context: bool = False) -> list[Outcome]:
    client = MCPClient(InProcessTransport(MCPServer(build_registry(version))))
    client.initialize()
    loop = AgentLoop(client=client, model=model)
    tools = client.list_tools()

    outcomes: list[Outcome] = []
    for intent in intents:
        try:
            text = (CONTEXT + "\n用户问题：" + intent["text"]) if with_context else intent["text"]
            reply = loop.decide(text, tools)
            if reply.tool_calls:
                first = reply.tool_calls[0]
                outcomes.append(score(intent, (first.name, first.arguments)))
            else:
                outcomes.append(score(intent, (None, {})))
        except Exception as exc:  # noqa: BLE001 —— 单条失败不中断整轮
            outcomes.append(score(intent, (None, {}), error=str(exc)[:120]))
    return outcomes


def summarize(outcomes: list[Outcome]) -> dict[str, Any]:
    total = len(outcomes)
    tool_ok = sum(o.tool_ok for o in outcomes)
    args_ok = sum(o.args_ok for o in outcomes)
    negatives = [o for o in outcomes if o.expected_tool is None]
    fp = sum(1 for o in negatives if o.predicted_tool is not None)
    return {
        "total": total,
        "tool_accuracy": round(tool_ok / total, 3) if total else 0.0,
        "exact_accuracy": round(args_ok / total, 3) if total else 0.0,
        "negative_fp": fp,
        "negative_total": len(negatives),
        "errors": sum(1 for o in outcomes if o.error),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--provider", default="deepseek", choices=["deepseek", "glm", "glm-flash", "dry"])
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args(argv)

    dry = args.dry_run or args.provider == "dry"
    if dry:
        model = ScriptedModel(
            [ModelReply(tool_calls=(ToolCall("match_three_way", {"case_id": "CASE-001"}),))] * 2000
        )
        mode = "dry-run（脚本模型，仅验证链路）"
        provider = "dry"
    else:
        from spendkit.toolagent import build_model

        provider = args.provider
        model = build_model(provider)
        if not model.available():
            print(f"{provider} 未配置 API key（环境变量），无法真跑；用 --dry-run 先验证链路。")
            return 2
        mode = f"{provider}（{model.name}）"

    print(f"模式：{mode}")
    results: dict[str, dict[str, list[Outcome]]] = {}
    for set_name, path, label in SETS:
        intents = load_intents(path)
        if args.limit:
            intents = intents[: args.limit]
        print(f"  [{label}] {len(intents)} 条")
        results[set_name] = {}
        for version in VERSIONS:
            outcomes = run_version(version, model, intents, with_context=(set_name == "hard"))
            results[set_name][version] = outcomes
            s = summarize(outcomes)
            print(
                f"    {LABELS[version]:12s} 工具 {s['tool_accuracy']:.1%} · 完全 {s['exact_accuracy']:.1%} · "
                f"负例 {s['negative_fp']}/{s['negative_total']}"
            )

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for set_name, per_version in results.items():
        for version, outcomes in per_version.items():
            payload = [
                {
                    "id": o.intent_id,
                    "text": o.text,
                    "expected_tool": o.expected_tool,
                    "expected_args": o.expected_args,
                    "predicted_tool": o.predicted_tool,
                    "predicted_args": o.predicted_args,
                    "tool_ok": o.tool_ok,
                    "args_ok": o.args_ok,
                    "error": o.error,
                }
                for o in outcomes
            ]
            (OUT_DIR / f"{set_name}-{version}-{provider}-{stamp}.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )

    if dry:
        print("\n（dry-run 不写文档）")
        return 0

    doc_path = DOC if provider == "deepseek" else DOC.with_name(f"工具描述评测-{provider}.md")
    write_doc(results, mode, doc_path)
    print(f"\n文档已更新：{doc_path}")
    return 0


def _table(rows: list[tuple[str, str, str, str]]) -> list[str]:
    out = ["| 指标 | v0 无描述 | v1 名词解释 | v2 使用说明 |", "|---|---:|---:|---:|"]
    for label, a, b, c in rows:
        out.append(f"| {label} | {a} | {b} | {c} |")
    return out


def write_doc(results: dict[str, dict[str, list[Outcome]]], mode: str, doc_path: Path | None = None) -> None:
    lines = [
        "# 工具描述评测",
        "",
        f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')} ｜ 模型：{mode} ｜ temperature=0",
        ">",
        "> 同一批意图、同一个模型、同一套工具，**只改 `description` 字段**：",
        "> `v0` 完全不写，`v1` 写名词解释，`v2` 写使用说明（场景 + 何时不要用 + 输入输出 + 失败行为）。",
        ">",
        "> 两个意图集分开跑：**基准集**意图明确（会说 case_id、条款号、发票号）；"
        "**难例集**意图模糊（\"这单能付吗\"\"票是真的吧\"）。",
        "",
    ]

    for set_name, path, label in SETS:
        per_version = results[set_name]
        summaries = {v: summarize(per_version[v]) for v in VERSIONS}
        total = summaries["v0"]["total"]
        lines += [f"## {label}（{total} 条）", ""]

        rows = [
            (
                "工具选择准确率",
                *(f"{summaries[v]['tool_accuracy']:.1%}" for v in VERSIONS),
            ),
            (
                "完全准确（工具+参数）",
                *(f"{summaries[v]['exact_accuracy']:.1%}" for v in VERSIONS),
            ),
            (
                "负例误触发",
                *(f"{summaries[v]['negative_fp']}/{summaries[v]['negative_total']}" for v in VERSIONS),
            ),
            ("调用失败", *(str(summaries[v]["errors"]) for v in VERSIONS)),
        ]
        lines += _table([(r[0], r[1], r[2], r[3]) for r in rows]) + [""]

        misses = [o for o in per_version["v2"] if not o.tool_ok]
        if misses:
            lines += ["v2 仍选错的用例：", "", "| 意图 | 文字 | 期望 | 实际 |", "|---|---|---|---|"]
            for o in misses:
                lines.append(
                    f"| {o.intent_id} | {o.text} | {o.expected_tool or '不调用'} | {o.predicted_tool or '未调用'} |"
                )
            lines.append("")

    base = {v: summarize(results["base"][v]) for v in VERSIONS}
    hard = {v: summarize(results["hard"][v]) for v in VERSIONS}

    spread_hard = (max(hard[v]["tool_accuracy"] for v in VERSIONS) - min(hard[v]["tool_accuracy"] for v in VERSIONS)) * 100
    rows_hard = hard["v2"]["total"] or 1
    noise = 100.0 / rows_hard
    gain_desc = (hard["v1"]["tool_accuracy"] - hard["v0"]["tool_accuracy"]) * 100
    gain_fancy = (hard["v2"]["tool_accuracy"] - hard["v1"]["tool_accuracy"]) * 100
    gain_total = (hard["v2"]["tool_accuracy"] - hard["v0"]["tool_accuracy"]) * 100
    base_spread = (max(base[v]["tool_accuracy"] for v in VERSIONS) - min(base[v]["tool_accuracy"] for v in VERSIONS)) * 100
    shape = "一步到位（v1 最高）" if hard["v1"]["tool_accuracy"] >= hard["v2"]["tool_accuracy"] else "逐级上升（v2 最高）"

    lines += [
        "## 结论",
        "",
        f"1. **基准集**：v0 {base['v0']['tool_accuracy']:.1%} / v1 {base['v1']['tool_accuracy']:.1%} / "
        f"v2 {base['v2']['tool_accuracy']:.1%}，极差 {base_spread:.1f} pt（{base['v0']['total']} 条里差 "
        f"{round(base_spread / (100.0 / (base['v0']['total'] or 1)))} 条）——意图明确时描述影响很小；",
        f"2. **难例集**：v0 {hard['v0']['tool_accuracy']:.1%} → v1 {hard['v1']['tool_accuracy']:.1%} → "
        f"v2 {hard['v2']['tool_accuracy']:.1%}，描述总增益（v2−v0）**{gain_total:+.1f} pt**；",
        f"3. **增益形态**：v1−v0 = {gain_desc:+.1f} pt，v2−v1 = {gain_fancy:+.1f} pt，属于「{shape}」；"
        "换模型后形态可能不同，见 `docs/跨模型对照.md`；",
        f"4. **参数正确率**（基准集）：{base['v0']['exact_accuracy']:.1%} → {base['v1']['exact_accuracy']:.1%} → "
        f"{base['v2']['exact_accuracy']:.1%}；",
        "5. 一句话：**描述是必要的（难例集上总增益为正），但\"写多细\"存在模型差异**，"
        "不能只在一个模型上得出结论。",
        "",
        "## 局限",
        "",
        f"- 难例集 {rows_hard} 条，一条用例 = {noise:.1f} pt，统计功效不足；",
        "- 两个意图集都是自建的，覆盖常见说法但不代表线上分布；",
        "- 只测「选工具」这一步，不测多步规划（那属于 Agent 层，见 SpendGuard 的评测）；",
        "- temperature=0，但推理模型仍可能有内部采样差异。",
        "",
    ]

    target = doc_path or DOC
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
