"""stdio 传输：一行一条 JSON-RPC 消息。

客户端（Claude Desktop / Cline / Cherry Studio / DSH）通过子进程拉起本服务，
用 stdin 发请求、stdout 收响应。**stdout 只能写协议消息**，日志必须走 stderr，
否则客户端会解析失败——这是写 MCP server 最容易踩的坑。
"""

from __future__ import annotations

import sys
from typing import IO, Iterable

from ..protocol import PARSE_ERROR, RPCError, dumps, parse
from ..server import MCPServer


def serve_stdio(server: MCPServer, stdin: IO[str] | None = None, stdout: IO[str] | None = None) -> None:
    source = stdin or sys.stdin
    sink = stdout or sys.stdout
    for line in source:
        message = line.strip()
        if not message:
            continue
        try:
            payload = parse(message)
        except RPCError as exc:
            _write(sink, exc.to_json(None))
            continue
        response = server.handle(payload)
        if response is not None:
            _write(sink, response)


def handle_lines(server: MCPServer, lines: Iterable[str]) -> list[dict]:
    """测试用：喂一批输入，返回全部响应。"""
    out: list[dict] = []
    for line in lines:
        message = line.strip()
        if not message:
            continue
        try:
            payload = parse(message)
        except RPCError as exc:
            out.append(exc.to_json(None))
            continue
        response = server.handle(payload)
        if response is not None:
            out.append(response)
    return out


def _write(sink: IO[str], payload: dict) -> None:
    sink.write(dumps(payload) + "\n")
    sink.flush()


__all__ = ["serve_stdio", "handle_lines", "PARSE_ERROR"]
