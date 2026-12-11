"""SpendKit：把支出合规能力发布为标准 MCP Server。

零第三方依赖——协议、工具注册、校验全部自己实现，方便任何环境一条命令跑起来。
"""

from .catalog import DESCRIPTIONS_V1, DESCRIPTIONS_V2, build_registry
from .protocol import MCP_PROTOCOL_VERSION, RPCError
from .registry import PromptSpec, Registry, ResourceSpec, ToolSpec
from .server import MCPServer

__version__ = "0.1.0"

__all__ = [
    "MCPServer",
    "MCP_PROTOCOL_VERSION",
    "RPCError",
    "Registry",
    "ToolSpec",
    "ResourceSpec",
    "PromptSpec",
    "build_registry",
    "DESCRIPTIONS_V1",
    "DESCRIPTIONS_V2",
    "__version__",
]
