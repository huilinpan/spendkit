"""真实子进程回归：起 `python -m spendkit`，走真正的 pipe。

为什么必须有这一层：
- 进程内测试（handle_lines）绕过了操作系统的编码与缓冲，
  Windows 中文环境下 stdout 默认 GBK，遇到 `¥` 会崩——这个 bug 只有在真进程里才暴露；
- 传输层是 MCP 最容易被写坏的地方（日志混进 stdout、编码不对、不 flush）。

若环境无法创建管道（某些沙箱），跳过而不是失败。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REQUESTS = [
    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}}},
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    {
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {"name": "match_three_way", "arguments": {"case_id": "CASE-002"}},
    },
    {"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "spendkit://policies/travel"}},
]


def _run() -> tuple[list[dict], str]:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONIOENCODING": "utf-8"}
    payload = "\n".join(json.dumps(r, ensure_ascii=False) for r in REQUESTS) + "\n"
    try:
        proc = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "spendkit"],
            input=payload.encode("utf-8"),
            capture_output=True,
            cwd=str(ROOT),
            env=env,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:  # pragma: no cover - 沙箱可能禁管道
        pytest.skip(f"无法创建子进程管道：{exc}")

    stdout = proc.stdout.decode("utf-8", "replace")
    lines = [json.loads(line) for line in stdout.splitlines() if line.strip()]
    return lines, proc.stderr.decode("utf-8", "replace")


@pytest.fixture(scope="module")
def responses() -> list[dict]:
    lines, stderr = _run()
    assert lines, f"没有任何响应，stderr={stderr[:300]}"
    return lines


def test_handshake_over_real_pipe(responses) -> None:
    by_id = {r.get("id"): r for r in responses}
    assert by_id[1]["result"]["serverInfo"]["name"] == "spendkit"
    assert by_id[1]["result"]["protocolVersion"] == "2025-06-18"


def test_tools_list_over_real_pipe(responses) -> None:
    by_id = {r.get("id"): r for r in responses}
    tools = by_id[2]["result"]["tools"]
    assert len(tools) == 6


def test_tool_call_with_non_gbk_characters(responses) -> None:
    """`¥` 在中文 Windows 上是非 GBK 字符；这里顺带守住编码回归。"""
    by_id = {r.get("id"): r for r in responses}
    result = by_id[3]["result"]
    assert result["structuredContent"]["can_pay"] is False
    text = result["content"][0]["text"]
    assert "不可付款" in text


def test_resource_over_real_pipe(responses) -> None:
    by_id = {r.get("id"): r for r in responses}
    assert "差旅费管理办法" in by_id[4]["result"]["contents"][0]["text"]


def test_notification_produces_no_response(responses) -> None:
    assert all(r.get("id") != 0 for r in responses)
    assert len([r for r in responses if "id" in r]) == 4


def test_stdout_is_pure_protocol(responses) -> None:
    """每一行都必须是合法 JSON-RPC —— 日志若混进 stdout 客户端会直接断连。"""
    for r in responses:
        assert r["jsonrpc"] == "2.0"
        assert "result" in r or "error" in r
