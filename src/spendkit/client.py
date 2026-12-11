"""最小 MCP 客户端。

两个传输：
- `InProcessTransport`：把消息序列化成 JSON 再解析回来，走**完全相同**的协议路径，
  便于测试和离线演示（不需要起子进程）；
- `StdioTransport`：真正拉起 `python -m spendkit` 子进程，用于连接真实客户端场景。

客户端只做协议，不懂业务——这样它也能拿去连别人的 MCP server。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .protocol import MCP_PROTOCOL_VERSION, dumps, parse
from .server import MCPServer


class Transport(Protocol):
    def send(self, message: dict[str, Any]) -> dict[str, Any]: ...

    def close(self) -> None: ...


class InProcessTransport:
    """进程内传输：仍然经过 JSON 序列化/反序列化，保证协议行为一致。"""

    def __init__(self, server: MCPServer) -> None:
        self._server = server

    def send(self, message: dict[str, Any]) -> dict[str, Any]:
        payload = parse(dumps(message))
        response = self._server.handle(payload)
        if response is None:
            return {"jsonrpc": "2.0", "id": message.get("id"), "result": {}}
        return response

    def close(self) -> None:  # pragma: no cover - 无资源可释放
        return None


class StdioTransport:
    """子进程传输。生产/联调用，测试环境可能无法创建管道。"""

    def __init__(self, command: list[str] | None = None, env: dict[str, str] | None = None) -> None:
        root = Path(__file__).resolve().parents[2]
        cmd = command or [sys.executable, "-m", "spendkit"]
        merged = {**os.environ, "PYTHONPATH": str(root / "src"), **(env or {})}
        self._proc = subprocess.Popen(  # noqa: S603
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            cwd=str(root),
            env=merged,
        )

    def send(self, message: dict[str, Any]) -> dict[str, Any]:
        assert self._proc.stdin and self._proc.stdout
        self._proc.stdin.write(dumps(message) + "\n")
        self._proc.stdin.flush()
        line = self._proc.stdout.readline()
        if not line:
            raise RuntimeError("服务端已退出")
        return json.loads(line)

    def close(self) -> None:
        if self._proc.poll() is None:
            self._proc.terminate()


@dataclass
class MCPClient:
    transport: Transport
    client_name: str = "spendkit-client"
    client_version: str = "0.1.0"
    _next_id: int = 0
    _initialized: bool = False

    # -------------------------------------------------- 底层
    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._next_id += 1
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            message["params"] = params
        response = self.transport.send(message)
        if "error" in response:
            raise MCPClientError(response["error"].get("code"), response["error"].get("message", ""))
        return response.get("result", {})

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self.transport.send(message)

    # -------------------------------------------------- 协议
    def initialize(self) -> dict[str, Any]:
        result = self.request(
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": self.client_name, "version": self.client_version},
            },
        )
        self.notify("notifications/initialized")
        self._initialized = True
        return result

    def list_tools(self) -> list[dict[str, Any]]:
        return self.request("tools/list").get("tools", [])

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.request("tools/call", {"name": name, "arguments": arguments or {}})

    def read_resource(self, uri: str) -> str:
        contents = self.request("resources/read", {"uri": uri}).get("contents", [])
        return contents[0]["text"] if contents else ""

    def get_prompt(self, name: str, arguments: dict[str, Any] | None = None) -> str:
        result = self.request("prompts/get", {"name": name, "arguments": arguments or {}})
        messages = result.get("messages", [])
        return messages[0]["content"]["text"] if messages else ""

    def close(self) -> None:
        self.transport.close()


class MCPClientError(RuntimeError):
    def __init__(self, code: int | None, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
