"""用已有结果重生成评测文档（不重复调模型）。

    python eval/regen_doc.py            # deepseek
    python eval/regen_doc.py glm        # glm-5.4
"""

from __future__ import annotations

import glob
import json
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
except Exception:  # noqa: BLE001
    pass

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from eval.run_eval import Outcome, write_doc  # noqa: E402

VERSIONS = ("v0", "v1", "v2")
SETS = ("base", "hard")
MODEL_NAMES = {"deepseek": "deepseek-chat", "glm": "glm-5.4", "glm-flash": "glm-4-flash"}


def latest(set_name: str, version: str, provider: str) -> Path:
    files = sorted((ROOT / "eval" / "results").glob(f"{set_name}-{version}-{provider}-*.json"))
    if not files and provider == "deepseek":
        files = [
            f
            for f in sorted((ROOT / "eval" / "results").glob(f"{set_name}-{version}-*.json"))
            if not any(tag in f.name for tag in ("-glm-", "-glm-flash-", "-dry-"))
        ]
    if not files:
        raise FileNotFoundError(f"{set_name}/{version}/{provider} 还没有结果，先跑 run_eval.py")
    return files[-1]


def main(argv: list[str]) -> int:
    provider = argv[0] if argv else "deepseek"
    results: dict[str, dict[str, list[Outcome]]] = {}
    for set_name in SETS:
        results[set_name] = {}
        for version in VERSIONS:
            rows = json.loads(latest(set_name, version, provider).read_text(encoding="utf-8"))
            results[set_name][version] = [
                Outcome(
                    intent_id=r["id"],
                    text=r["text"],
                    expected_tool=r["expected_tool"],
                    expected_args=r["expected_args"],
                    predicted_tool=r["predicted_tool"],
                    predicted_args=r["predicted_args"],
                    tool_ok=r["tool_ok"],
                    args_ok=r["args_ok"],
                    error=r.get("error", ""),
                )
                for r in rows
            ]
    target = ROOT / "docs" / ("工具描述评测.md" if provider == "deepseek" else f"工具描述评测-{provider}.md")
    write_doc(results, f"{provider}（{MODEL_NAMES.get(provider, provider)}）", target)
    print(f"regenerated for {provider}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
