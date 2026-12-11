"""`python -m spendkit` 直接起一个 stdio MCP server。

环境变量（都可选，默认走演示配置）：
    SPENDKIT_TOKEN   令牌，默认 demo
    SPENDKIT_SCOPES  该令牌的权限，默认 read（逗号分隔）
    SPENDKIT_RATE    每主体每分钟调用上限，默认 30
    SPENDKIT_AUDIT   审计日志路径（JSONL）；不设则只存内存
"""

from __future__ import annotations

import sys

from .security import from_env
from .server import MCPServer
from .transport.stdio import serve_stdio


def main() -> int:
    server = MCPServer()
    guard, auditor = from_env()
    server.guard = guard
    print(
        f"spendkit {server.server_version} 已启动（stdio）\n"
        f"工具 {len(server.registry.tools())} / 资源 {len(server.registry.resources())} / "
        f"提示词 {len(server.registry.prompts())} · 审计 {'落盘 ' + str(auditor.path) if auditor.path else '内存'}",
        file=sys.stderr,
    )
    serve_stdio(server)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
