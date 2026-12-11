"""安全层测试：权限、限流、审计。

这几条是"能不能交给别人用"的分界线：
没权限要拒、调太快要拒且告诉等多久、无论成败都要留痕。
"""

from __future__ import annotations

import json

import pytest

from spendkit.protocol import RATE_LIMITED, UNAUTHORIZED, RPCError
from spendkit.registry import Registry, ToolSpec
from spendkit.security import Auditor, Authenticator, Principal, RateLimiter, args_hash, build_guard
from spendkit.server import MCPServer


def _spec(name: str = "echo", scopes: tuple[str, ...] = ("read",)) -> ToolSpec:
    return ToolSpec(
        name=name,
        title=name,
        description="回显",
        input_schema={"type": "object", "properties": {}, "required": []},
        handler=lambda: {"ok": True},
        scopes=scopes,
    )


def _server_with(spec: ToolSpec, guard) -> MCPServer:
    reg = Registry()
    reg.add_tool(spec)
    server = MCPServer(reg)
    server.guard = guard
    return server


# ---------------------------------------------------------------- 身份


def test_anonymous_allowed_by_default_in_demo() -> None:
    auth = Authenticator({})
    principal = auth.resolve(None)
    assert principal.name == "anonymous"
    assert principal.can(("read",))


def test_unknown_token_rejected() -> None:
    auth = Authenticator({"good": ("read",)})
    with pytest.raises(RPCError) as exc:
        auth.resolve("bad")
    assert exc.value.code == UNAUTHORIZED


def test_principal_scope_check() -> None:
    p = Principal("svc", frozenset({"read"}))
    assert p.can(("read",))
    assert not p.can(("read", "write"))


# ---------------------------------------------------------------- 权限


def test_scope_denied_raises_unauthorized() -> None:
    auditor = Auditor()
    guard = build_guard(authenticator=Authenticator({}), limiter=RateLimiter(), auditor=auditor, token=None)
    server = _server_with(_spec("danger", scopes=("admin",)), guard)
    resp = server.handle(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "danger", "arguments": {}}}
    )
    assert resp["error"]["code"] == UNAUTHORIZED
    assert "admin" in resp["error"]["message"]
    assert auditor.records[-1]["error"] == "scope"


# ---------------------------------------------------------------- 限流


def test_rate_limit_raises_with_retry_hint() -> None:
    limiter = RateLimiter(limit=2, window=60.0)
    limiter.check("u", now=0.0)
    limiter.check("u", now=1.0)
    with pytest.raises(RPCError) as exc:
        limiter.check("u", now=2.0)
    assert exc.value.code == RATE_LIMITED
    assert exc.value.data["limit"] == 2


def test_rate_limit_window_slides() -> None:
    limiter = RateLimiter(limit=1, window=10.0)
    limiter.check("u", now=0.0)
    with pytest.raises(RPCError):
        limiter.check("u", now=5.0)
    limiter.check("u", now=11.0)  # 窗口滑过，重新可用


def test_rate_limit_is_per_principal() -> None:
    limiter = RateLimiter(limit=1, window=60.0)
    limiter.check("a", now=0.0)
    limiter.check("b", now=0.0)  # 不影响别人


# ---------------------------------------------------------------- 审计


def test_audit_records_success() -> None:
    auditor = Auditor()
    guard = build_guard(authenticator=Authenticator({}), limiter=RateLimiter(), auditor=auditor, token=None)
    server = _server_with(_spec(), guard)
    server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "echo", "arguments": {}}})
    record = auditor.records[-1]
    assert record["ok"] is True
    assert record["tool"] == "echo"
    assert record["principal"] == "anonymous"
    assert len(record["args_hash"]) == 16


def test_audit_records_rate_limit_failure() -> None:
    auditor = Auditor()
    guard = build_guard(
        authenticator=Authenticator({}), limiter=RateLimiter(limit=0), auditor=auditor, token=None
    )
    server = _server_with(_spec(), guard)
    resp = server.handle(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "echo", "arguments": {}}}
    )
    assert resp["error"]["code"] == RATE_LIMITED
    assert auditor.records[-1]["error"] == "rate_limited"


def test_auditor_writes_jsonl() -> None:
    """写盘验证用仓库内路径——沙箱下 pytest 的 tmp_path 在系统临时目录，写不进去。"""
    from pathlib import Path

    path = Path("build/test-audit.jsonl")
    if path.exists():
        path.unlink()
    auditor = Auditor(path)
    auditor.record(principal="p", tool="t", ok=True)
    lines = path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["tool"] == "t"
    path.unlink()


def test_args_hash_is_stable_and_order_insensitive() -> None:
    assert args_hash({"a": 1, "b": 2}) == args_hash({"b": 2, "a": 1})
    assert args_hash({"a": 1}) != args_hash({"a": 2})
