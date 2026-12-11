"""MCP 服务端：方法分发 + 协议语义。

只做分发，不做 IO（IO 在 transport/）。这样同一份逻辑可以挂 stdio、HTTP 或测试用内存管道。
"""

from __future__ import annotations

import json
from typing import Any, Callable

from .catalog import build_registry
from .protocol import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    MCP_PROTOCOL_VERSION,
    METHOD_NOT_FOUND,
    RESOURCE_NOT_FOUND,
    RPCError,
    is_notification,
    result,
    tool_result,
)
from .registry import Registry, ToolSpec

Guard = Callable[[ToolSpec, dict[str, Any]], None]


class MCPServer:
    def __init__(
        self,
        registry: Registry | None = None,
        *,
        version: str = "v2",
        name: str = "spendkit",
        server_version: str = "0.1.0",
        instructions: str | None = None,
    ) -> None:
        self.registry = registry or build_registry(version)
        self.name = name
        self.server_version = server_version
        self.instructions = instructions or (
            "SpendKit 是只读的支出合规工具集：判断一笔款能否支付、给出依据条款与页码。"
            "所有工具只读，不会修改任何数据。"
        )
        self.initialized = False
        self.guard: Guard | None = None
        self._handlers = {
            "initialize": self._initialize,
            "notifications/initialized": lambda params: None,
            "ping": lambda params: {},
            "tools/list": self._tools_list,
            "tools/call": self._tools_call,
            "resources/list": self._resources_list,
            "resources/read": self._resources_read,
            "prompts/list": self._prompts_list,
            "prompts/get": self._prompts_get,
        }

    # ------------------------------------------------------------ 入口
    def handle(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        request_id = payload.get("id")
        method = payload.get("method")
        params = payload.get("params") or {}

        if not isinstance(method, str):
            if is_notification(payload):
                return None
            return RPCError(INVALID_PARAMS, "缺少 method").to_json(request_id)

        handler = self._handlers.get(method)
        if handler is None:
            if is_notification(payload):
                return None
            return RPCError(METHOD_NOT_FOUND, f"不支持的方法：{method}").to_json(request_id)

        try:
            value = handler(params)
        except RPCError as exc:
            if is_notification(payload):
                return None
            return exc.to_json(request_id)
        except Exception as exc:  # noqa: BLE001 —— 内部异常不暴露细节
            if is_notification(payload):
                return None
            return RPCError(INTERNAL_ERROR, "服务端内部错误", {"type": type(exc).__name__}).to_json(request_id)

        if is_notification(payload) or value is None:
            return None
        return result(request_id, value)

    # ------------------------------------------------------------ 方法
    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        self.initialized = True
        return {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {
                "tools": {"listChanged": False},
                "resources": {"subscribe": False, "listChanged": False},
                "prompts": {"listChanged": False},
            },
            "serverInfo": {"name": self.name, "version": self.server_version},
            "instructions": self.instructions,
        }

    def _tools_list(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"tools": [spec.to_mcp() for spec in self.registry.tools()]}

    def _tools_call(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(name, str):
            raise RPCError(INVALID_PARAMS, "tools/call 需要 name")
        if not isinstance(args, dict):
            raise RPCError(INVALID_PARAMS, "arguments 必须是对象")

        spec = self.registry.tool(name)
        self.registry.validate_args(spec, args)
        if self.guard is not None:
            self.guard(spec, args)

        try:
            data = spec.handler(**args)
        except RPCError as exc:
            # 执行期错误用 isError 返回，让模型能读到并自行纠正
            return tool_result(text=f"调用失败：{exc.message}", structured={"error": exc.message}, is_error=True)

        return tool_result(text=_render_text(name, data), structured=data)

    def _resources_list(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"resources": [spec.to_mcp() for spec in self.registry.resources()]}

    def _resources_read(self, params: dict[str, Any]) -> dict[str, Any]:
        uri = params.get("uri")
        if not isinstance(uri, str):
            raise RPCError(INVALID_PARAMS, "resources/read 需要 uri")
        spec = self.registry.resource_for(uri)
        try:
            text = spec.loader(uri)
        except KeyError as exc:
            raise RPCError(RESOURCE_NOT_FOUND, f"资源不存在：{uri}", {"missing": str(exc)}) from exc
        return {"contents": [{"uri": uri, "mimeType": spec.mime_type, "text": text}]}

    def _prompts_list(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"prompts": [spec.to_mcp() for spec in self.registry.prompts()]}

    def _prompts_get(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(name, str):
            raise RPCError(INVALID_PARAMS, "prompts/get 需要 name")
        spec = self.registry.prompt(name)
        missing = [a["name"] for a in spec.arguments if a.get("required") and a["name"] not in args]
        if missing:
            raise RPCError(INVALID_PARAMS, f"缺少提示词参数：{missing}")
        text = spec.builder(**args)
        return {
            "description": spec.description,
            "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
        }


def _render_text(name: str, data: dict[str, Any]) -> str:
    """给模型看的自然语言摘要；结构化数据放在 structuredContent 里供程序消费。"""
    if name == "match_three_way":
        head = "可以付款" if data["can_pay"] else f"不可付款（建议 {data['disposition']}）"
        findings = data.get("findings", [])
        if not findings:
            return f"{data['case_id']}：{head}，7 项检查全部通过。"
        lines = [f"{data['case_id']}：{head}，发现 {len(findings)} 项问题："]
        for f in findings:
            detail = ""
            if f.get("expected") or f.get("actual"):
                detail = f"（期望 {f.get('expected') or '—'}，实际 {f.get('actual') or '—'}）"
            lines.append(f"- [{f['severity']}] {f['code']}：{f['message']}{detail}")
        return "\n".join(lines)
    if name == "cite_clause":
        return f"{data['clause_no']} {data['title']}（第 {data['page']} 页）：{data['text']}"
    if name == "lookup_policy":
        if not data["hits"]:
            return "制度库无命中：该场景可能未被制度覆盖，建议转人工。"
        return "\n".join(f"- [{h['policy_id']}] {h['title']}：{h['text'][:80]}…" for h in data["hits"])
    return json.dumps(data, ensure_ascii=False)
