"""协议冒烟：模拟一个 MCP 客户端与本服务对话，打印每步结果。

    python scripts/smoke.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
except Exception:  # noqa: BLE001
    pass

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from spendkit.server import MCPServer  # noqa: E402
from spendkit.transport.stdio import handle_lines  # noqa: E402


def call(mid: int, method: str, params: dict | None = None) -> str:
    payload = {"jsonrpc": "2.0", "id": mid, "method": method}
    if params is not None:
        payload["params"] = params
    return json.dumps(payload, ensure_ascii=False)


def main() -> int:
    server = MCPServer()
    lines = [
        call(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "0"}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        call(2, "tools/list"),
        call(3, "tools/call", {"name": "match_three_way", "arguments": {"case_id": "CASE-002"}}),
        call(4, "tools/call", {"name": "cite_clause", "arguments": {"case_id": "CASE-002", "clause_no": "3.2"}}),
        call(5, "tools/call", {"name": "normalize_money", "arguments": {"text": "壹万贰仟叁佰肆拾伍元陆角柒分"}}),
        call(6, "resources/read", {"uri": "spendkit://policies/purchase"}),
        call(7, "prompts/get", {"name": "review_document_set", "arguments": {"case_id": "CASE-002"}}),
        call(8, "tools/call", {"name": "match_three_way", "arguments": {"case_id": "NOPE"}}),
        call(9, "no/such/method"),
    ]

    responses = handle_lines(server, lines)
    by_id = {r.get("id"): r for r in responses}

    print("=== 1. initialize ===")
    init = by_id[1]["result"]
    print(f"protocolVersion={init['protocolVersion']}  server={init['serverInfo']['name']} v{init['serverInfo']['version']}")
    print(f"capabilities={list(init['capabilities'])}")

    print("\n=== 2. tools/list ===")
    tools = by_id[2]["result"]["tools"]
    for t in tools:
        print(f"- {t['name']:20s} {t['title']}")

    print("\n=== 3. match_three_way(CASE-002) ===")
    print(by_id[3]["result"]["content"][0]["text"])

    print("\n=== 4. cite_clause(3.2) ===")
    print(by_id[4]["result"]["content"][0]["text"])

    print("\n=== 5. normalize_money(大写) ===")
    print(json.dumps(by_id[5]["result"]["structuredContent"], ensure_ascii=False))

    print("\n=== 6. resources/read(policies/purchase) ===")
    print(by_id[6]["result"]["contents"][0]["text"][:80], "…")

    print("\n=== 7. prompts/get ===")
    print(by_id[7]["result"]["messages"][0]["content"]["text"][:100], "…")

    print("\n=== 8. 不存在 case（应是 isError 而不是崩溃）===")
    r8 = by_id[8]["result"]
    print(f"isError={r8.get('isError')}  text={r8['content'][0]['text']}")

    print("\n=== 9. 未知方法 ===")
    print(json.dumps(by_id[9]["error"], ensure_ascii=False))

    print(f"\n响应数 {len(responses)}（notifications/initialized 不产生响应）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
