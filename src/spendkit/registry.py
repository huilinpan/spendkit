"""工具 / 资源 / 提示词的注册表。

三件事：
1. **唯一事实来源**：名字、描述、inputSchema 都在这里，`tools/list` 直接由它生成；
2. **参数校验**：按 inputSchema 的 required + type 做轻校验，不引第三方库；
3. **描述即产品**：`description` 是模型选工具的唯一依据，所以要写得像"使用说明书"，
   不是"名词解释"（评测见 docs/工具描述评测.md）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .protocol import INVALID_PARAMS, RPCError

ToolHandler = Callable[..., Any]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    title: str
    description: str
    input_schema: dict[str, Any]
    handler: ToolHandler
    scopes: tuple[str, ...] = ("read",)
    annotations: dict[str, Any] = field(
        default_factory=lambda: {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True}
    )

    def to_mcp(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.input_schema,
            "annotations": self.annotations,
        }


@dataclass(frozen=True)
class ResourceSpec:
    uri_template: str
    name: str
    description: str
    mime_type: str
    loader: Callable[[str], str]
    scopes: tuple[str, ...] = ("read",)

    def to_mcp(self) -> dict[str, Any]:
        return {
            "uri": self.uri_template,
            "name": self.name,
            "description": self.description,
            "mimeType": self.mime_type,
        }


@dataclass(frozen=True)
class PromptSpec:
    name: str
    description: str
    arguments: tuple[dict[str, Any], ...]
    builder: Callable[..., str]

    def to_mcp(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "arguments": list(self.arguments)}


class Registry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self._resources: dict[str, ResourceSpec] = {}
        self._prompts: dict[str, PromptSpec] = {}

    # -------------------------------------------------- 注册
    def add_tool(self, spec: ToolSpec) -> None:
        if spec.name in self._tools:
            raise ValueError(f"工具重名：{spec.name}")
        self._tools[spec.name] = spec

    def add_resource(self, spec: ResourceSpec) -> None:
        if spec.uri_template in self._resources:
            raise ValueError(f"资源重名：{spec.uri_template}")
        self._resources[spec.uri_template] = spec

    def add_prompt(self, spec: PromptSpec) -> None:
        if spec.name in self._prompts:
            raise ValueError(f"提示词重名：{spec.name}")
        self._prompts[spec.name] = spec

    # -------------------------------------------------- 查询
    def tools(self) -> list[ToolSpec]:
        return list(self._tools.values())

    def tool(self, name: str) -> ToolSpec:
        if name not in self._tools:
            raise RPCError(-32602, f"未知工具：{name}", {"available": sorted(self._tools)})
        return self._tools[name]

    def resources(self) -> list[ResourceSpec]:
        return list(self._resources.values())

    def resource_for(self, uri: str) -> ResourceSpec:
        # 按模板前缀匹配：spendkit://cases/{id} 匹配 spendkit://cases/W3-N001
        for template, spec in self._resources.items():
            prefix = template.split("{")[0]
            if uri.startswith(prefix):
                return spec
        raise RPCError(-32002, f"未知资源：{uri}", {"available": sorted(self._resources)})

    def prompts(self) -> list[PromptSpec]:
        return list(self._prompts.values())

    def prompt(self, name: str) -> PromptSpec:
        if name not in self._prompts:
            raise RPCError(-32602, f"未知提示词：{name}")
        return self._prompts[name]

    # -------------------------------------------------- 校验
    @staticmethod
    def validate_args(spec: ToolSpec, args: dict[str, Any]) -> dict[str, Any]:
        """按 inputSchema 做最小校验：必填、类型、多余字段。"""
        schema = spec.input_schema
        props: dict[str, Any] = schema.get("properties", {})
        required: list[str] = schema.get("required", [])

        missing = [k for k in required if k not in args]
        if missing:
            raise RPCError(INVALID_PARAMS, f"{spec.name} 缺少必填参数：{missing}")

        unknown = [k for k in args if k not in props]
        if unknown and schema.get("additionalProperties") is False:
            raise RPCError(INVALID_PARAMS, f"{spec.name} 收到未知参数：{unknown}")

        type_map = {
            "string": str,
            "integer": int,
            "number": (int, float),
            "boolean": bool,
            "object": dict,
            "array": list,
        }
        for key, value in args.items():
            expected = props.get(key, {}).get("type")
            if expected in type_map and not isinstance(value, type_map[expected]):
                raise RPCError(INVALID_PARAMS, f"{spec.name} 参数 {key} 应为 {expected}")
        return args
