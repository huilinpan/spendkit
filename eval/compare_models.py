"""跨模型对照：把不同 provider 的最新结果并排，看"描述增益"是否随模型强弱变化。

    python eval/compare_models.py                # 默认 deepseek + glm
    python eval/compare_models.py deepseek glm glm-flash

输出：docs/跨模型对照.md
"""

from __future__ import annotations

import glob
import json
import sys
from datetime import datetime
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
except Exception:  # noqa: BLE001
    pass

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "eval" / "results"
DOC = ROOT / "docs" / "跨模型对照.md"

SETS = (("base", "基准集（意图明确）"), ("hard", "难例集（意图模糊）"))
VERSIONS = ("v0", "v1", "v2")
LABELS = {"v0": "无描述", "v1": "名词解释", "v2": "使用说明"}
KNOWN_PROVIDERS = {"deepseek", "glm", "glm-flash", "dry"}


def latest(provider: str, set_name: str, version: str) -> Path | None:
    files = sorted(RESULTS.glob(f"{set_name}-{version}-{provider}-*.json"))
    if not files and provider == "deepseek":
        # 早期结果文件名里没有 provider 段
        legacy = [
            f
            for f in sorted(RESULTS.glob(f"{set_name}-{version}-*.json"))
            if not any(f"-{p}-" in f.name for p in KNOWN_PROVIDERS)
        ]
        files = legacy
    return files[-1] if files else None


def accuracy(rows: list[dict]) -> tuple[float, int]:
    ok = sum(1 for r in rows if r["tool_ok"])
    return (ok / len(rows) if rows else 0.0, len(rows))


def load(provider: str) -> dict[tuple[str, str], tuple[float, int]] | None:
    out: dict[tuple[str, str], tuple[float, int]] = {}
    for set_name, _ in SETS:
        for version in VERSIONS:
            path = latest(provider, set_name, version)
            if path is None:
                return None
            rows = json.loads(path.read_text(encoding="utf-8"))
            out[(set_name, version)] = accuracy(rows)
    return out


def main(argv: list[str]) -> int:
    providers = argv or ["deepseek", "glm"]
    data = {}
    for provider in providers:
        loaded = load(provider)
        if loaded is None:
            print(f"跳过 {provider}：结果不全（先跑 eval/run_eval.py --provider {provider}）")
            continue
        data[provider] = loaded

    if not data:
        print("没有任何可对照的结果")
        return 2

    lines = [
        "# 跨模型对照",
        "",
        f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')} ｜ temperature=0 ｜ 意图集与工具完全相同，只换底层模型",
        ">",
        "> 目的是回答：**工具描述的价值，是否随模型变弱而变大？**",
        "",
    ]

    for set_name, label in SETS:
        total = next(iter(data.values()))[(set_name, "v0")][1]
        lines += [
            f"## {label}（{total} 条）",
            "",
            "| 模型 | 无描述 | 名词解释 | 使用说明 | v1−v0 | v2−v0 |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for provider, table in data.items():
            cells = [table[(set_name, v)][0] for v in VERSIONS]
            lines.append(
                f"| {provider} | {cells[0]:.1%} | {cells[1]:.1%} | {cells[2]:.1%} | "
                f"{(cells[1] - cells[0]) * 100:+.1f} pt | {(cells[2] - cells[0]) * 100:+.1f} pt |"
            )
        lines.append("")

    lines += ["## 读法", ""]
    for provider, table in data.items():
        base = table[("base", "v1")][0]
        hard = table[("hard", "v1")][0]
        lines.append(f"- **{provider}**：基准集 {base:.1%} / 难例集 {hard:.1%}，差距 {(base - hard) * 100:.1f} pt")
    lines += [
        "",
        "若难例集上强弱模型的差距明显大于基准集，说明**难例集确实在考「抗模糊」能力**；",
        "若描述增益（v1 − v0）在弱模型上更大，说明**描述对弱模型更重要**——这也符合直觉：",
        "强模型能靠工具名和常识补齐的语义，弱模型补不上。",
        "",
        "## 局限",
        "",
        "- 每个模型每档只有一套结果，没有做多次采样；",
        "- 只用了一个旗舰（glm-5.4）与一个通用（deepseek-chat）模型，样本量小；",
        "- temperature=0 但推理模型仍可能有内部采样差异。",
        "",
    ]

    DOC.parent.mkdir(parents=True, exist_ok=True)
    DOC.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:40]))
    print(f"\n已写入 {DOC}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
