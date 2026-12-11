"""Streamable HTTP 传输测试：会话、鉴权、SSE、状态码。

真的起一个 HTTP 服务（端口 0 由系统分配），用 urllib 发请求——
和真实客户端走的是同一条路径。
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from spendkit.client import HTTPTransport, MCPClient
from spendkit.transport.http import make_server

MCP_PATH = "/mcp"


@pytest.fixture(scope="module")
def base_url():
    httpd = make_server(port=0)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        httpd.shutdown()
        httpd.server_close()


def _post(url: str, payload, *, token: str | None = "demo", session: str | None = None, accept: str | None = None):
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if session:
        headers["Mcp-Session-Id"] = session
    if accept:
        headers["Accept"] = accept
    request = urllib.request.Request(
        url + MCP_PATH, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers=headers, method="POST"
    )
    try:
        resp = urllib.request.urlopen(request, timeout=10)  # noqa: S310
        return resp.status, dict(resp.headers), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read().decode("utf-8", "replace")


def _init(url: str) -> str:
    status, headers, body = _post(
        url, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}}}
    )
    assert status == 200, body
    return headers.get("Mcp-Session-Id")


# ---------------------------------------------------------------- 会话


def test_initialize_returns_session_id(base_url) -> None:
    status, headers, body = _post(
        base_url, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}}}
    )
    assert status == 200
    assert headers.get("Mcp-Session-Id")
    assert json.loads(body)["result"]["serverInfo"]["name"] == "spendkit"


def test_tools_list_requires_session(base_url) -> None:
    status, _, body = _post(base_url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert status == 404
    assert "会话" in body


def test_tools_list_with_session(base_url) -> None:
    sid = _init(base_url)
    status, _, body = _post(base_url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, session=sid)
    assert status == 200
    assert len(json.loads(body)["result"]["tools"]) == 6


def test_delete_ends_session(base_url) -> None:
    sid = _init(base_url)
    request = urllib.request.Request(base_url + MCP_PATH, headers={"Mcp-Session-Id": sid}, method="DELETE")
    with urllib.request.urlopen(request, timeout=10) as resp:  # noqa: S310
        assert resp.status == 204
    status, _, _ = _post(base_url, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, session=sid)
    assert status == 404


# ---------------------------------------------------------------- 鉴权


def test_missing_token_is_401(base_url) -> None:
    status, headers, _ = _post(base_url, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token=None)
    assert status == 401
    assert "Bearer" in headers.get("WWW-Authenticate", "")


def test_wrong_token_is_401(base_url) -> None:
    status, _, _ = _post(
        base_url, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, token="wrong"
    )
    assert status == 401


# ---------------------------------------------------------------- 协议语义


def test_notification_returns_202(base_url) -> None:
    sid = _init(base_url)
    status, _, body = _post(base_url, {"jsonrpc": "2.0", "method": "notifications/initialized"}, session=sid)
    assert status == 202
    assert body == ""


def test_sse_response_when_requested(base_url) -> None:
    sid = _init(base_url)
    status, headers, body = _post(
        base_url,
        {"jsonrpc": "2.0", "id": 9, "method": "tools/list"},
        session=sid,
        accept="application/json, text/event-stream",
    )
    assert status == 200
    assert "text/event-stream" in headers.get("Content-Type", "")
    assert body.startswith("event: message")
    assert '"tools"' in body


def test_batch_request_returns_array(base_url) -> None:
    sid = _init(base_url)
    status, _, body = _post(
        base_url,
        [
            {"jsonrpc": "2.0", "id": 10, "method": "ping"},
            {"jsonrpc": "2.0", "id": 11, "method": "tools/list"},
        ],
        session=sid,
    )
    assert status == 200
    data = json.loads(body)
    assert isinstance(data, list) and len(data) == 2


def test_get_mcp_is_405(base_url) -> None:
    try:
        urllib.request.urlopen(base_url + MCP_PATH, timeout=10)  # noqa: S310
    except urllib.error.HTTPError as exc:
        assert exc.code == 405
        assert "POST" in exc.headers.get("Allow", "")
    else:  # pragma: no cover
        pytest.fail("GET /mcp 应返回 405")


def test_health_endpoint(base_url) -> None:
    with urllib.request.urlopen(base_url + "/health", timeout=10) as resp:  # noqa: S310
        data = json.loads(resp.read())
    assert data["ok"] is True
    assert data["tools"] == 6


# ---------------------------------------------------------------- 客户端端到端


def test_http_client_end_to_end(base_url) -> None:
    client = MCPClient(HTTPTransport(base_url + MCP_PATH))
    info = client.initialize()
    assert info["serverInfo"]["name"] == "spendkit"
    assert len(client.list_tools()) == 6
    result = client.call_tool("match_three_way", {"case_id": "CASE-002"})
    assert result["structuredContent"]["can_pay"] is False
    assert client.read_resource("spendkit://policies/purchase").startswith("# 采购付款管理办法")
    client.close()
