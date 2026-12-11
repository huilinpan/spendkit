"""`python -m spendkit` 直接起一个 stdio MCP server。"""

from __future__ import annotations

from .server import MCPServer
from .transport.stdio import serve_stdio


def main() -> int:
    server = MCPServer()
    print(
        f"spendkit {server.server_version} · MCP {server.name} 已启动（stdio）\n"
        f"工具 {len(server.registry.tools())} 个 / 资源 {len(server.registry.resources())} 个 / "
        f"提示词 {len(server.registry.prompts())} 个",
        file=__import__("sys").stderr,
    )
    serve_stdio(server)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
