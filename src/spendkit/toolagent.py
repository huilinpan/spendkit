"""模型驱动的工具调用：把 MCP 的工具清单交给模型，让它自己选。

这个模块只做三件事，保持薄：
1. `to_openai_tools()`：把 MCP 的 `inputSchema` 转成 OpenAI function 格式；
2. `OpenAICompatModel` + `PROVIDERS`：任意 OpenAI 兼容端点（DeepSeek / 智谱 GLM …），
   全部走 stdlib urllib，零依赖；
3. `AgentLoop`：模型要调工具就执行、把结果回填，直到给出最终回答。

**评测直接复用 `decide()`**——只让模型做"选哪个工具、传什么参数"这一步，
不执行、不生成答案，这样测的纯粹是工具描述的质量。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Protocol

from .client import MCPClient


# ---------------------------------------------------------------- 转换


def to_openai_tools(mcp_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """MCP tools/list → OpenAI tools 参数。schema 原样透传，只补 type。"""
    out: list[dict[str, Any]] = []
    for tool in mcp_tools:
        out.append(
            {
                "type": "function",
                "function": {
                    "name": tool["name"],
                    "description": tool["description"],
                    "parameters": tool["inputSchema"],
                },
            }
        )
    return out


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ModelReply:
    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    raw: dict[str, Any] = field(default_factory=dict)


class ModelClient(Protocol):
    name: str

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> ModelReply: ...


# ---------------------------------------------------------------- 模型


@dataclass(frozen=True)
class ProviderConfig:
    """一个 OpenAI 兼容端点。新增模型只需往 PROVIDERS 里加一行。"""

    name: str
    base_url: str
    model: str
    key_envs: tuple[str, ...]


PROVIDERS: dict[str, ProviderConfig] = {
    "deepseek": ProviderConfig(
        name="deepseek",
        base_url="https://api.deepseek.com",
        model="deepseek-chat",
        key_envs=("DEEPSEEK_API_KEY", "LLM_API_KEY"),
    ),
    "glm": ProviderConfig(
        name="glm",
        base_url="https://open.bigmodel.cn/api/paas/v4",
        model="glm-5.4",
        key_envs=("ZHIPU_API_KEY", "GLM_API_KEY", "LLM_API_KEY"),
    ),
    # 便宜档：同一平台的小模型，用于"强弱模型"对照
    "glm-flash": ProviderConfig(
        name="glm-flash",
        base_url="https://open.bigmodel.cn/api/paas/v4",
        model="glm-4-flash",
        key_envs=("ZHIPU_API_KEY", "GLM_API_KEY", "LLM_API_KEY"),
    ),
}


class OpenAICompatModel:
    """最小 OpenAI 兼容客户端：一次 POST，处理 tool_calls 与重试。"""

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "",
        *,
        temperature: float = 0.0,
        timeout: float = 60.0,
        max_retries: int = 3,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._model = model
        self._key = api_key
        self._temperature = temperature
        self._timeout = timeout
        self._max_retries = max_retries
        self.name = model

    def available(self) -> bool:
        return bool(self._key)

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> ModelReply:
        if not self._key:
            raise RuntimeError(f"{self._model} 未配置 API key")

        payload: dict[str, Any] = {"model": self._model, "messages": messages, "temperature": self._temperature}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"}

        last_error: Exception | None = None
        for attempt in range(self._max_retries):
            request = urllib.request.Request(f"{self._base}/chat/completions", data=body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(request, timeout=self._timeout) as resp:  # noqa: S310
                    data = json.loads(resp.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:200]
                last_error = RuntimeError(f"HTTP {exc.code}: {detail}")
                # 429/5xx 值得重试；4xx 其余（鉴权、模型名错）立即失败
                if exc.code == 429 or exc.code >= 500:
                    time.sleep(min(2**attempt, 4))
                    continue
                raise last_error from exc
            except (urllib.error.URLError, TimeoutError) as exc:
                last_error = RuntimeError(f"网络错误：{exc}")
                time.sleep(min(2**attempt, 4))
                continue
        else:
            raise last_error or RuntimeError("请求失败")

        message = data["choices"][0]["message"]
        calls = tuple(
            ToolCall(c["function"]["name"], json.loads(c["function"].get("arguments") or "{}"))
            for c in message.get("tool_calls", []) or []
        )
        return ModelReply(text=message.get("content") or "", tool_calls=calls, raw=data)


def build_model(provider: str) -> OpenAICompatModel:
    """按名字装配模型；key 从环境变量读，绝不写进代码。"""
    if provider not in PROVIDERS:
        raise ValueError(f"未知 provider：{provider}，可选 {sorted(PROVIDERS)}")
    cfg = PROVIDERS[provider]
    key = next((os.environ[e] for e in cfg.key_envs if os.environ.get(e)), "")
    return OpenAICompatModel(cfg.base_url, cfg.model, key)


# 向后兼容：旧脚本里 import 过这个名字
DeepSeekModel = OpenAICompatModel


# ---------------------------------------------------------------- 循环


@dataclass
class AgentLoop:
    client: MCPClient
    model: ModelClient
    max_steps: int = 4
    system: str = (
        "你是支出合规审核助手。需要事实时必须调用工具，不要凭记忆回答金额、日期或条款。"
        "工具都只读；不确定参数时先调用更基础的查询工具。"
    )

    def decide(self, user_text: str, tools: list[dict[str, Any]] | None = None) -> ModelReply:
        """只做一次工具决策，不执行——评测用这个。"""
        mcp_tools = tools if tools is not None else self.client.list_tools()
        messages = [{"role": "system", "content": self.system}, {"role": "user", "content": user_text}]
        return self.model.complete(messages, to_openai_tools(mcp_tools))

    def ask(self, user_text: str) -> dict[str, Any]:
        """完整闭环：决策 → 执行 → 回填 → 再决策，直到给出最终回答。"""
        tools = self.client.list_tools()
        openai_tools = to_openai_tools(tools)
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self.system},
            {"role": "user", "content": user_text},
        ]
        trace: list[dict[str, Any]] = []

        for _ in range(self.max_steps):
            reply = self.model.complete(messages, openai_tools)
            if not reply.tool_calls:
                return {"answer": reply.text, "trace": trace, "steps": len(trace)}

            messages.append(
                {
                    "role": "assistant",
                    "content": reply.text or None,
                    "tool_calls": [
                        {
                            "id": f"call_{i}",
                            "type": "function",
                            "function": {"name": c.name, "arguments": json.dumps(c.arguments, ensure_ascii=False)},
                        }
                        for i, c in enumerate(reply.tool_calls)
                    ],
                }
            )
            for i, call in enumerate(reply.tool_calls):
                result = self.client.call_tool(call.name, call.arguments)
                text = result.get("content", [{}])[0].get("text", "")
                trace.append({"tool": call.name, "arguments": call.arguments, "is_error": result.get("isError", False)})
                messages.append({"role": "tool", "tool_call_id": f"call_{i}", "content": text})

        return {"answer": "达到最大步数仍未得出结论", "trace": trace, "steps": len(trace)}


class ScriptedModel:
    """测试用：按顺序返回预设回复。"""

    def __init__(self, replies: list[ModelReply]) -> None:
        self._replies = list(replies)
        self.name = "scripted"
        self.calls: list[list[dict[str, Any]]] = []

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> ModelReply:
        self.calls.append(messages)
        return self._replies.pop(0) if self._replies else ModelReply(text="（没有更多预设回复）")
