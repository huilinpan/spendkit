"""HTTP 传输：MCP Streamable HTTP 的最小实现。

规范要点（2025-06-18）：
- **单端点**（默认 `/mcp`），客户端 POST 一条 JSON-RPC 消息（历史版本允许批量）；
- 响应可以是 `application/json`，也可以是 `text/event-stream`（SSE）——
  客户端会在 `Accept` 里同时列两种，服务端挑一种；
- `initialize` 时服务端**可以**下发 `Mcp-Session-Id`，之后客户端必须在请求头带回；
- 纯通知（没有 id）返回 **202 Accepted** 且无响应体；
- `GET /mcp` 用于服务端主动推送，不支持时必须返回 **405**；
- `DELETE /mcp` 结束会话。

这里没有实现：服务端主动推送（GET SSE）、断线续传（Last-Event-ID）、OAuth 发现。
"""

from __future__ import annotations

import json
import sys
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from ..protocol import INVALID_REQUEST, PARSE_ERROR, RPCError, dumps
from ..security import CURRENT_TOKEN, Authenticator, Auditor, DEMO_TOKEN
from ..server import MCPServer

MCP_PATH = "/mcp"


def _bearer(header: str | None) -> str | None:
    if not header:
        return None
    parts = header.split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


class MCPHTTPHandler(BaseHTTPRequestHandler):
    server_version = "SpendKit-MCP/0.1"
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------ 注入属性
    # 由 make_server 挂在 HTTPServer 实例上；handler 通过 self.server 取
    @property
    def mcp(self) -> MCPServer:
        return self.server.mcp  # type: ignore[attr-defined]

    @property
    def authenticator(self) -> Authenticator:
        return self.server.authenticator  # type: ignore[attr-defined]

    @property
    def auditor(self) -> Auditor:
        return self.server.auditor  # type: ignore[attr-defined]

    @property
    def sessions(self) -> set[str]:
        return self.server.sessions  # type: ignore[attr-defined]

    @property
    def require_session(self) -> bool:
        return self.server.require_session  # type: ignore[attr-defined]

    # ------------------------------------------------------------ 工具
    def log_message(self, fmt: str, *args: Any) -> None:  # 静音访问日志
        pass

    def _send(self, status: int, body: bytes, ctype: str, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, status: int, payload: Any, headers: dict[str, str] | None = None) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", headers)

    def _rpc_error(self, status: int, code: int, message: str, req_id: Any = None, headers: dict[str, str] | None = None) -> None:
        self._json(status, RPCError(code, message).to_json(req_id), headers)

    def _authorize(self) -> str | None:
        token = _bearer(self.headers.get("Authorization"))
        if token is None:
            token = self.headers.get("X-SpendKit-Token")
        if token is None:
            self._json(
                HTTPStatus.UNAUTHORIZED,
                {"error": "missing_token", "hint": f"请在 Authorization: Bearer <token> 中提供令牌，演示令牌为 {DEMO_TOKEN}"},
                {"WWW-Authenticate": 'Bearer realm="spendkit"'},
            )
            return None
        try:
            self.authenticator.resolve(token)
        except RPCError as exc:
            self._json(HTTPStatus.UNAUTHORIZED, {"error": "invalid_token", "message": exc.message}, {"WWW-Authenticate": 'Bearer realm="spendkit"'})
            return None
        return token

    def _session_ok(self, payload: Any) -> tuple[bool, str | None]:
        """initialize 不需要会话；其余请求按配置要求带 Mcp-Session-Id。"""
        method = payload.get("method") if isinstance(payload, dict) else None
        if method == "initialize":
            return True, None
        sid = self.headers.get("Mcp-Session-Id")
        if not self.require_session:
            return True, sid
        if not sid or sid not in self.sessions:
            return False, sid
        return True, sid

    # ------------------------------------------------------------ 路由
    def do_POST(self) -> None:  # noqa: N802
        if self.path.split("?")[0] != MCP_PATH:
            self._json(HTTPStatus.NOT_FOUND, {"error": "not_found", "hint": f"MCP 端点是 {MCP_PATH}"})
            return

        # 先把请求体读完再鉴权：HTTP/1.1 下不读体会让连接复位，客户端拿到的是 WinError 10053 而不是 401
        length = int(self.headers.get("Content-Length") or 0)
        if length > 1_000_000:
            self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "payload_too_large"})
            return
        raw = self.rfile.read(length).decode("utf-8", "replace") if length else ""

        token = self._authorize()
        if token is None:
            return

        try:
            data = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            self._rpc_error(HTTPStatus.BAD_REQUEST, PARSE_ERROR, "JSON 解析失败")
            return

        if isinstance(data, dict):
            batch = [data]
        elif isinstance(data, list) and data:
            batch = data
        else:
            self._rpc_error(HTTPStatus.BAD_REQUEST, INVALID_REQUEST, "请求必须是 JSON-RPC 对象或非空数组")
            return

        for item in batch:
            if not isinstance(item, dict) or item.get("jsonrpc") != "2.0" or "method" not in item:
                self._rpc_error(HTTPStatus.BAD_REQUEST, INVALID_REQUEST, "元素必须是合法的 JSON-RPC 2.0 请求")
                return

        ok, _ = self._session_ok(batch[0])
        if not ok:
            self._rpc_error(
                HTTPStatus.NOT_FOUND,
                INVALID_REQUEST,
                "会话无效或缺失 Mcp-Session-Id",
            )
            return

        CURRENT_TOKEN.set(token)
        responses: list[dict[str, Any]] = []
        new_session: str | None = None
        for message in batch:
            if message.get("method") == "initialize" and new_session is None:
                new_session = uuid.uuid4().hex
                self.sessions.add(new_session)
            response = self.mcp.handle(message)
            if response is not None:
                responses.append(response)

        headers = {"Mcp-Session-Id": new_session} if new_session else {}

        if not responses:
            # 纯通知：202 + 空体
            self._send(HTTPStatus.ACCEPTED, b"", "text/plain; charset=utf-8", headers)
            return

        accept = (self.headers.get("Accept") or "").lower()
        if "text/event-stream" in accept:
            body = "".join(f"event: message\ndata: {dumps(r)}\n\n" for r in responses)
            self._send(HTTPStatus.OK, body.encode("utf-8"), "text/event-stream; charset=utf-8", headers)
            return

        payload_out = responses[0] if len(responses) == 1 else responses
        self._json(HTTPStatus.OK, payload_out, headers)

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        if path == "/health":
            self._json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "server": self.mcp.name,
                    "version": self.mcp.server_version,
                    "transport": "streamable-http",
                    "tools": len(self.mcp.registry.tools()),
                },
            )
            return
        if path == MCP_PATH:
            self._json(
                HTTPStatus.METHOD_NOT_ALLOWED,
                {"error": "method_not_allowed", "message": "本服务不支持服务端主动推送（GET SSE）"},
                {"Allow": "POST, DELETE"},
            )
            return
        self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

    def do_DELETE(self) -> None:  # noqa: N802
        if self.path.split("?")[0] != MCP_PATH:
            self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
            return
        sid = self.headers.get("Mcp-Session-Id")
        if sid:
            self.sessions.discard(sid)
        self._send(HTTPStatus.NO_CONTENT, b"", "text/plain; charset=utf-8")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._send(HTTPStatus.NO_CONTENT, b"", "text/plain; charset=utf-8", {"Allow": "POST, GET, DELETE, OPTIONS"})


def make_server(
    mcp: MCPServer | None = None,
    *,
    host: str = "127.0.0.1",
    port: int = 8080,
    token: str = DEMO_TOKEN,
    scopes: tuple[str, ...] = ("read",),
    require_session: bool = True,
) -> ThreadingHTTPServer:
    server = MCPServer() if mcp is None else mcp
    httpd = ThreadingHTTPServer((host, port), MCPHTTPHandler)
    httpd.mcp = server  # type: ignore[attr-defined]
    httpd.authenticator = Authenticator({token: scopes})  # type: ignore[attr-defined]
    httpd.auditor = Auditor()  # type: ignore[attr-defined]
    httpd.sessions = set()  # type: ignore[attr-defined]
    httpd.require_session = require_session  # type: ignore[attr-defined]
    return httpd


def serve_http(
    mcp: MCPServer | None = None,
    *,
    host: str = "127.0.0.1",
    port: int = 8080,
    token: str = DEMO_TOKEN,
) -> None:
    httpd = make_server(mcp, host=host, port=port, token=token)
    print(f"SpendKit MCP over HTTP: http://{host}:{port}{MCP_PATH}  (health: /health)", file=sys.stderr)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:  # pragma: no cover
        pass
    finally:
        httpd.server_close()


__all__ = ["MCP_PATH", "make_server", "serve_http"]
