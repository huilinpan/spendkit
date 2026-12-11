"""安全层：身份 → 权限 → 限流 → 审计。

四件事分开做，因为它们的失败语义不同：
    UNAUTHORIZED  身份/权限问题 —— 协议级错误，客户端应停止重试
    RATE_LIMITED  配额问题     —— 可重试，但要让调用方知道等多久
    审计           无论成功失败都要留痕 —— 事后追溯"谁在什么时候调了什么"

演示默认给一个 `demo` 令牌（只读）；生产用环境变量注入，不写死。
"""

from __future__ import annotations

import hashlib
import json
import time
from collections import defaultdict, deque
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from .protocol import RATE_LIMITED, UNAUTHORIZED, RPCError
from .registry import ToolSpec

DEMO_TOKEN = "demo"

# 当前请求的令牌：stdio 一次性设置，HTTP 每个请求设置（线程各自持有上下文）
CURRENT_TOKEN: ContextVar[str | None] = ContextVar("spendkit_token", default=None)
Guard = Callable[[ToolSpec, dict[str, Any]], None]


@dataclass(frozen=True)
class Principal:
    name: str
    scopes: frozenset[str]

    def can(self, required: tuple[str, ...]) -> bool:
        return set(required) <= self.scopes


class Authenticator:
    """token → 主体。没配令牌时退化为只读匿名（仅供本地演示）。"""

    def __init__(self, tokens: Mapping[str, tuple[str, ...]] | None = None, *, allow_anonymous: bool = True) -> None:
        self._tokens = dict(tokens or {})
        self._allow_anonymous = allow_anonymous

    def resolve(self, token: str | None) -> Principal:
        if token is None or token == "":
            if self._allow_anonymous:
                return Principal(name="anonymous", scopes=frozenset({"read"}))
            raise RPCError(UNAUTHORIZED, "缺少 SPENDKIT_TOKEN")
        if token not in self._tokens:
            raise RPCError(UNAUTHORIZED, "令牌无效")
        return Principal(name=token, scopes=frozenset(self._tokens[token]))


@dataclass
class RateLimiter:
    """滑动窗口。按主体计数，超限返回需要等待的秒数。"""

    limit: int = 30
    window: float = 60.0
    _events: dict[str, deque[float]] = field(default_factory=lambda: defaultdict(deque))

    def check(self, key: str, now: float | None = None) -> None:
        stamp = time.monotonic() if now is None else now
        bucket = self._events[key]
        while bucket and stamp - bucket[0] > self.window:
            bucket.popleft()
        if len(bucket) >= self.limit:
            oldest = bucket[0] if bucket else stamp
            retry = max(0.0, self.window - (stamp - oldest))
            raise RPCError(
                RATE_LIMITED,
                f"调用过于频繁，请 {retry:.1f} 秒后重试",
                {"limit": self.limit, "window_seconds": self.window},
            )
        bucket.append(stamp)


class Auditor:
    """审计日志：内存留痕 + 可选落盘 JSONL。只追加，不改写。"""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.records: list[dict[str, Any]] = []
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, **fields: Any) -> dict[str, Any]:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            **fields,
        }
        self.records.append(payload)
        if self.path is not None:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
        return payload


def args_hash(args: Mapping[str, Any]) -> str:
    raw = json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def build_guard(
    *,
    authenticator: Authenticator,
    limiter: RateLimiter,
    auditor: Auditor,
    token: str | None,
) -> Guard:
    """返回一个可以挂到 MCPServer.guard 上的校验函数。"""

    def guard(spec: ToolSpec, args: dict[str, Any]) -> None:
        started = time.perf_counter()
        principal = authenticator.resolve(CURRENT_TOKEN.get() or token)

        if not principal.can(spec.scopes):
            auditor.record(
                principal=principal.name,
                tool=spec.name,
                args_hash=args_hash(args),
                ok=False,
                error="scope",
                required=list(spec.scopes),
            )
            raise RPCError(
                UNAUTHORIZED,
                f"主体 {principal.name} 无权调用 {spec.name}（需要 {'/'.join(spec.scopes)}）",
                {"required_scopes": list(spec.scopes), "granted": sorted(principal.scopes)},
            )

        try:
            limiter.check(principal.name)
        except RPCError as exc:
            auditor.record(
                principal=principal.name,
                tool=spec.name,
                args_hash=args_hash(args),
                ok=False,
                error="rate_limited",
            )
            raise exc

        auditor.record(
            principal=principal.name,
            tool=spec.name,
            args_hash=args_hash(args),
            ok=True,
            elapsed_ms=round((time.perf_counter() - started) * 1000, 3),
        )

    return guard


def from_env() -> tuple[Guard | None, Auditor]:
    """按环境变量装配安全层。未配置令牌时退化为只读匿名（演示模式）。"""
    import os

    token = os.environ.get("SPENDKIT_TOKEN") or DEMO_TOKEN
    raw_scopes = os.environ.get("SPENDKIT_SCOPES", "read")
    tokens = {token: tuple(s.strip() for s in raw_scopes.split(",") if s.strip())}
    limit = int(os.environ.get("SPENDKIT_RATE", "30"))
    audit_path = os.environ.get("SPENDKIT_AUDIT")

    auditor = Auditor(Path(audit_path) if audit_path else None)
    guard = build_guard(
        authenticator=Authenticator(tokens),
        limiter=RateLimiter(limit=limit),
        auditor=auditor,
        token=token,
    )
    return guard, auditor


__all__ = [
    "DEMO_TOKEN",
    "Auditor",
    "Authenticator",
    "Principal",
    "RateLimiter",
    "args_hash",
    "build_guard",
    "from_env",
]
