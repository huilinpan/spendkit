> **已归档（2026.12）**：本项目已合并进 **[SpendGuard](https://github.com/huilinpan/spendguard)** 的 `src/spendguard/mcp/`。
>
> 合并原因：SpendKit 的业务判定是 SpendGuard 的精简复刻，两套逻辑并存会带来口径漂移风险；
> 合并后工具直接调用真引擎（15 类异常 + 三套评测），并删除了底层是假数据的 `check_budget` / `verify_invoice`。
>
> 本仓库保留完整历史、协议层实现与那轮"工具描述对照实验"，作为过程记录。
# SpendKit

**把「支出合规审核」发布成一个标准 MCP Server：6 个只读工具，任何 MCP 客户端都能接。**

[![CI](https://github.com/huilinpan/spendkit/actions/workflows/ci.yml/badge.svg)](https://github.com/huilinpan/spendkit/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.12-blue)]()
[![deps](https://img.shields.io/badge/dependencies-0-brightgreen)]()
[![MCP](https://img.shields.io/badge/MCP-2025--06--18-purple)]()

---

## 一句话

> 一个财务同事问"这单能不能付"，AI 需要的是**工具**，不是又一段提示词。
> SpendKit 把三方匹配、条款引用、制度检索这些能力做成 MCP 工具，让任何一个 Agent 都能调。

配套项目：[SpendGuard](https://github.com/huilinpan/spendguard)（完整的审核 Agent）——
**SpendGuard 是工具的使用方，SpendKit 是工具的供给方。**

## 为什么单独做一个 MCP server

| 常见做法 | 问题 |
|---|---|
| 把业务逻辑写进 Agent 的 prompt | 换一个 Agent 就要重写一遍 |
| 每个 Agent 各自接一套 API | N 个 Agent × M 个数据源 |
| **发布成 MCP server** | **写一次，Claude / Cline / Cherry Studio / 自己的 Agent 都能接** |

## 30 秒接入（stdio，默认）

把下面这段加进客户端的 MCP 配置（Cline、Cherry Studio、Trae、Claude Desktop 通用）：

```json
{
  "mcpServers": {
    "spendkit": {
      "command": "python",
      "args": ["-m", "spendkit"],
      "env": {
        "PYTHONPATH": "C:/path/to/spendkit/src",
        "SPENDKIT_TOKEN": "demo"
      }
    }
  }
}
```

不需要 `pip install` 任何东西——**零第三方依赖**。详细步骤见 [接入指南](docs/接入指南.md)。

接入后问它一句：

> "CASE-002 这单能不能付？"

正常返回：

```
CASE-002：不可付款（建议 reject），发现 6 项问题：
- [block] supplier_mismatch：供应商主体与合同不一致（期望 北京云启科技有限公司，实际 北京云启信息技术有限公司）
- [block] tax_rate_mismatch：税率与合同不符（期望 0.13，实际 0.09）
- [block] qty_mismatch：实收数量与订单不符（期望 10，实际 9）
- [block] over_invoice_amount：付款申请超过发票金额（期望 120000.00，实际 150000.00）
- [block] duplicate_payment：发票重复申请
- [block] payee_mismatch：收款账户与合同约定不符（重点风控项）
```

## 也可以跑 HTTP（Streamable HTTP）

stdio 适合本地客户端拉起；要让**多个客户端共享一个服务**（或部署到服务器），用 HTTP：

```bash
PYTHONPATH=src python -m spendkit --http --port 8080 --token demo
```

```bash
# 健康检查
curl http://127.0.0.1:8080/health

# initialize（响应头里有 Mcp-Session-Id）
curl -s -D- -X POST http://127.0.0.1:8080/mcp \
  -H "Authorization: Bearer demo" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{}}}'

# 带上会话调用工具
curl -s -X POST http://127.0.0.1:8080/mcp \
  -H "Authorization: Bearer demo" \
  -H "Mcp-Session-Id: <上一步返回的值>" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"match_three_way","arguments":{"case_id":"CASE-002"}}}'
```

| 行为 | 实现 |
|---|---|
| 端点 | 单端点 `/mcp`（+ `/health`） |
| 响应格式 | `Accept` 含 `text/event-stream` 时回 SSE，否则回 JSON |
| 会话 | `initialize` 下发 `Mcp-Session-Id`，后续请求必须带回 |
| 纯通知 | `202 Accepted` + 空体 |
| 结束会话 | `DELETE /mcp` |
| `GET /mcp` | 返回 `405`（本服务不做服务端主动推送） |
| 鉴权 | `Authorization: Bearer <token>`，缺失/错误 → `401` + `WWW-Authenticate` |

Python 客户端（自带 `HTTPTransport`）：

```python
from spendkit.client import HTTPTransport, MCPClient

client = MCPClient(HTTPTransport("http://127.0.0.1:8080/mcp", token="demo"))
client.initialize()
print(client.call_tool("match_three_way", {"case_id": "CASE-002"})["content"][0]["text"])
```

> 实测输出：`session: 6884790daab4 … server: spendkit` / `tools: 6` / `不可付款（建议 reject），发现 6 项问题`

## 工具（6 个，全部只读）

| 工具 | 做什么 | 典型问法 |
|---|---|---|
| `match_three_way` | 7 项一致性判定，给出能否付款 | "这单能不能付？" |
| `cite_clause` | 取条款原文 + 页码 | "合同 3.2 条写的什么？" |
| `lookup_policy` | 检索公司制度 | "住宿标准是多少？" |
| `check_budget` | 查成本中心预算 | "CC-IT-001 还剩多少？" |
| `verify_invoice` | 发票查验（演示数据） | "这张票是真的吗？" |
| `normalize_money` | 金额归一（支持中文大写） | "壹万贰仟元整是多少？" |

**没有写操作**：不下单、不付款、不改数据。MCP `annotations` 里也声明了 `readOnlyHint: true`。

另外提供 3 个资源（案件摘要 / 合同全文 / 制度原文）和 1 个提示词（标准审核流程）。

## 安全模型

```
令牌 → 主体(name, scopes) → 逐工具 scope 校验 → 滑动窗口限流 → 审计日志
```

| 失败类型 | 返回 | 为什么这样设计 |
|---|---|---|
| 令牌无效 | JSON-RPC `-32001` | 协议级错误，客户端应停止重试 |
| 权限不足 | `-32001` + 需要的 scope | 让调用方知道该申请什么 |
| 调用过频 | `-32005` + 重试秒数 | 可重试，但要告诉等多久 |
| 业务错误（案件不存在） | `isError: true` | **让模型读到并自我纠正**，而不是断连 |

审计（JSONL，只追加）：`ts / principal / tool / args_hash / ok / error / elapsed_ms`。

## 评测：工具描述到底值多少

同一批意图、同一套工具，**只改 `description` 字段**，跑两个模型（temperature=0）：

**deepseek-chat**

| 意图集 | v0 无描述 | v1 名词解释 | v2 使用说明 |
|---|---:|---:|---:|
| 基准集（50 条，意图明确） | 100% | 98% | 100% |
| 难例集（28 条，意图模糊） | 64.3% | **75.0%** | 71.4% |

**glm-5.4（旗舰）**

| 意图集 | v0 无描述 | v1 名词解释 | v2 使用说明 |
|---|---:|---:|---:|
| 基准集（50 条，意图明确） | 94.0% | 96.0% | 96.0% |
| 难例集（28 条，意图模糊） | 67.9% | 71.4% | **75.0%** |

**结论**：

1. **难例集上，两个模型的"描述总增益"完全一致：+7.1 pt**（v2−v0）——
   描述确实有用，而且这个结论不依赖换哪个模型；
2. **但增益的形态不同**：deepseek 在 v1 就一步到位（+10.7），glm 是逐级上升（+3.6 / +3.6）。
   所以"哪一版描述最好"是模型相关的，不能一概而论；
3. **基准集上旗舰模型反而更差**（glm-5.4 94–96% vs deepseek-chat 100%）——
   在"选工具"这个窄任务上，贵不等于准；
4. 基准集接近天花板，说明**意图明确时描述是冗余的**——工具名本身已经把语义说清了。

详细过程见 [工具描述评测](docs/工具描述评测.md)（5 轮迭代、两次自我推翻）与
[跨模型对照](docs/跨模型对照.md)。

## 一个真实 bug（写在这里因为它是这套设计的存在理由）

第一版在 Windows 上跑，`tools/list` 之后的响应全部丢失。原因：

> MCP 规定 UTF-8，但中文 Windows 的 `sys.stdout` 默认是 GBK，
> 工具描述里的 `¥`（U+00A5）无法编码，`UnicodeEncodeError` 打断了整条响应流。

进程内测试完全测不出来——因为 `StringIO` 没有编码问题。
所以 `tests/test_stdio_subprocess.py` 真的起一个子进程走 pipe。
**协议层的 bug 只有真进程能抓到。**

## 目录

```
src/spendkit/
  protocol.py     JSON-RPC 2.0 + MCP 错误码
  registry.py     工具/资源/提示词注册 + schema 校验
  catalog.py      6 个工具的 schema + 三档描述 + 资源 + 提示词
  server.py       方法分发（initialize/tools/resources/prompts）
  security.py     身份/权限/限流/审计
  transport/      stdio（强制 UTF-8）
  client.py       MCP 客户端（进程内 + 子进程两种传输）
  toolagent.py    模型驱动的工具调用循环
  domain.py       五类单据 + 7 条判定 + 样例数据
eval/             50 + 28 条意图、三档对照、结果 JSON
tests/            82 条测试（含真实子进程）
docs/             接入指南 / 架构 / 评测 / 简历
```

## 快速自测

```bash
# 1) 单元测试
PYTHONPATH=src python -m pytest -q

# 2) 协议冒烟（不需要客户端）
PYTHONPATH=src python scripts/smoke.py

# 3) 描述评测（--dry-run 只验证链路，不花钱）
PYTHONPATH=src python eval/run_eval.py --dry-run

# 4) 真跑：任选一个 provider（需对应环境变量）
PYTHONPATH=src python eval/run_eval.py --provider deepseek    # DEEPSEEK_API_KEY
PYTHONPATH=src python eval/run_eval.py --provider glm         # ZHIPU_API_KEY（glm-5.4）
PYTHONPATH=src python eval/compare_models.py deepseek glm     # 生成跨模型对照
```

## 局限（诚实版）

| 局限 | 说明 |
|---|---|
| 业务判定是精简版 | 7 条检查，完整版 15 类在 SpendGuard |
| 发票查验是 mock | 真实实现应接税务接口 |
| 没有 OAuth 发现 | 现在是静态令牌，生产需要接入授权服务器 |
| 意图集自建 | 50 + 28 条，不代表线上分布；难例集仅 28 条，统计功效不足 |
| 只测了一个模型 | 换弱模型结论可能相反——这是最值得补的实验 |

## License

MIT
