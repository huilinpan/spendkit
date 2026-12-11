"""协议一致性测试：握手、方法分发、错误码、通知不响应。

这些是 MCP 客户端会依赖的行为，改一处就可能让所有客户端连不上。
"""

from __future__ import annotations

import json

import pytest

from spendkit.protocol import MCP_PROTOCOL_VERSION
from spendkit.server import MCPServer
from spendkit.transport.stdio import handle_lines


@pytest.fixture()
def server() -> MCPServer:
    return MCPServer()


def _req(mid, method, params=None):
    msg = {"jsonrpc": "2.0", "id": mid, "method": method}
    if params is not None:
        msg["params"] = params
    return json.dumps(msg, ensure_ascii=False)


def _call(server, method, params=None, mid=1):
    return server.handle(json.loads(_req(mid, method, params)))


# ---------------------------------------------------------------- 握手


def test_initialize_returns_protocol_and_capabilities(server) -> None:
    resp = _call(server, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
    result = resp["result"]
    assert result["protocolVersion"] == MCP_PROTOCOL_VERSION
    assert set(result["capabilities"]) == {"tools", "resources", "prompts"}
    assert result["serverInfo"]["name"] == "spendkit"
    assert result["instructions"]


def test_initialized_notification_has_no_response(server) -> None:
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_ping(server) -> None:
    assert server.handle({"jsonrpc": "2.0", "id": 1, "method": "ping"})["result"] == {}


# ---------------------------------------------------------------- 方法分发


def test_unknown_method_returns_method_not_found(server) -> None:
    resp = server.handle({"jsonrpc": "2.0", "id": 9, "method": "no/such"})
    assert resp["error"]["code"] == -32601


def test_missing_method_returns_invalid_request(server) -> None:
    resp = server.handle({"jsonrpc": "2.0", "id": 9})
    assert resp["error"]["code"] == -32602


def test_parse_error_from_transport(server) -> None:
    out = handle_lines(server, ["{not json"])
    assert out[0]["error"]["code"] == -32700


def test_notification_errors_are_silent(server) -> None:
    """通知不能有响应，哪怕处理失败——否则客户端会把它当请求回包。"""
    out = handle_lines(server, ['{"jsonrpc":"2.0","method":"tools/call","params":{}}'])
    assert out == []


# ---------------------------------------------------------------- 工具


def test_tools_list_shape(server) -> None:
    tools = _call(server, "tools/list")["result"]["tools"]
    assert len(tools) == 6
    for t in tools:
        assert t["name"] and t["description"]
        assert t["inputSchema"]["type"] == "object"
        assert t["annotations"]["readOnlyHint"] is True


def test_tools_call_returns_text_and_structured(server) -> None:
    resp = _call(server, "tools/call", {"name": "match_three_way", "arguments": {"case_id": "CASE-001"}})
    result = resp["result"]
    assert result["content"][0]["type"] == "text"
    assert "可以付款" in result["content"][0]["text"]
    assert result["structuredContent"]["can_pay"] is True


def test_missing_required_argument_is_invalid_params(server) -> None:
    resp = _call(server, "tools/call", {"name": "cite_clause", "arguments": {"case_id": "CASE-001"}})
    assert resp["error"]["code"] == -32602
    assert "clause_no" in resp["error"]["message"]


def test_unknown_argument_rejected(server) -> None:
    resp = _call(
        server,
        "tools/call",
        {"name": "match_three_way", "arguments": {"case_id": "CASE-001", "extra": 1}},
    )
    assert resp["error"]["code"] == -32602


def test_unknown_tool_is_invalid_params(server) -> None:
    resp = _call(server, "tools/call", {"name": "nope", "arguments": {}})
    assert resp["error"]["code"] == -32602


def test_execution_error_returns_is_error_not_crash(server) -> None:
    """业务错误用 isError 返回，让模型自己纠正，而不是让客户端断连。"""
    resp = _call(server, "tools/call", {"name": "match_three_way", "arguments": {"case_id": "NOPE"}})
    result = resp["result"]
    assert result["isError"] is True
    assert "未找到案件" in result["content"][0]["text"]


# ---------------------------------------------------------------- 资源与提示词


def test_resources_list_and_read(server) -> None:
    resources = _call(server, "resources/list")["result"]["resources"]
    assert len(resources) == 3
    resp = _call(server, "resources/read", {"uri": "spendkit://policies/travel"})
    text = resp["result"]["contents"][0]["text"]
    assert "差旅费管理办法" in text


def test_resource_not_found(server) -> None:
    resp = _call(server, "resources/read", {"uri": "spendkit://cases/NOPE"})
    assert resp["error"]["code"] == -32002


def test_prompts_get_and_missing_argument(server) -> None:
    ok = _call(server, "prompts/get", {"name": "review_document_set", "arguments": {"case_id": "CASE-001"}})
    assert "CASE-001" in ok["result"]["messages"][0]["content"]["text"]
    bad = _call(server, "prompts/get", {"name": "review_document_set", "arguments": {}})
    assert bad["error"]["code"] == -32602


def test_stdout_only_contains_protocol_messages(server) -> None:
    """传输层每行都必须是合法 JSON-RPC——日志混进来会让客户端解析失败。"""
    out = handle_lines(server, [_req(1, "tools/list")])
    assert len(out) == 1
    assert out[0]["jsonrpc"] == "2.0"
