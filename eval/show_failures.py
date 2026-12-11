"""查看某次评测的失败明细。

    python eval/show_failures.py hard v2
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


def main(argv: list[str]) -> int:
    set_name = argv[0] if argv else "hard"
    version = argv[1] if len(argv) > 1 else "v2"
    files = sorted((ROOT / "eval" / "results").glob(f"{set_name}-{version}-*.json"))
    if not files:
        print(f"没有找到 {set_name}/{version} 的结果，先跑 eval/run_eval.py")
        return 2
    rows = json.loads(files[-1].read_text(encoding="utf-8"))
    bad = [r for r in rows if not r["tool_ok"]]
    print(f"{files[-1].name}  失败 {len(bad)}/{len(rows)}\n")
    for r in bad:
        print(f"{r['id']:4s} {r['text'][:20]:22s} 期望={str(r['expected_tool']):18s} 实际={r['predicted_tool']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
