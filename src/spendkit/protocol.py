"""JSON-RPC 2.0 与 MCP 错误码。

MCP 的传输层就是"按行分隔的 JSON-RPC 2.0"：一行一条消息，UTF-8。
这里只定义消息结构与标准错误码，不做 IO——IO 在 transport/ 里。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

JSONRPC_VERSION = "2.0"

# MCP 协议版本（服务端在 initialize 时回自己的版本，客户端不兼容应当断开）
MCP_PROTOCOL_VERSION = "2025-06-18"

# JSON-RPC 2.0 标准错误码
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

# MCP 业务错误码（-32000 ~ -32099 留给实现）
RESOURCE_NOT_FOUND = -32002
TOOL_NOT_FOUND = -32003
UNAUTHORIZED = -32001
RATE_LIMITED = -32005


@dataclass(frozen=True)
class RPCError(Exception):
    """可以安全返回给客户端的错误。message 会原样出现在响应里，不要放内部堆栈。"""

    code: int
    message: str
    data: dict[str, Any] = field(default_factory=dict)

    def to_json(self, request_id: Any) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.data:
            payload["data"] = self.data
        return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "error": payload}


def result(request_id: Any, value: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "result": value}


def notification(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    msg: dict[str, Any] = {"jsonrpc": JSONRPC_VERSION, "method": method}
    if params is not None:
        msg["params"] = params
    return msg


def parse(message: str) -> dict[str, Any]:
    """解析一行输入。返回 dict；结构非法抛 RPCError。"""
    try:
        payload = json.loads(message)
    except json.JSONDecodeError as exc:
        raise RPCError(PARSE_ERROR, f"JSON 解析失败：{exc.msg}") from exc
    if not isinstance(payload, dict):
        raise RPCError(INVALID_REQUEST, "消息必须是 JSON 对象")
    if payload.get("jsonrpc") != JSONRPC_VERSION:
        raise RPCError(INVALID_REQUEST, "缺少或错误的 jsonrpc 版本")
    return payload


def is_notification(payload: dict[str, Any]) -> bool:
    return "id" not in payload


def dumps(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


# ---------------------------------------------------------------- 结果构造


def text_content(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def tool_result(
    *,
    text: str,
    structured: dict[str, Any] | None = None,
    is_error: bool = False,
) -> dict[str, Any]:
    """MCP 的 tools/call 结果：content 是必需的，structuredContent 是新版的加分项。"""
    out: dict[str, Any] = {"content": [text_content(text)]}
    if structured is not None:
        out["structuredContent"] = structured
    if is_error:
        out["isError"] = True
    return out
