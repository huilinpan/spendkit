# SpendKit

**把「支出合规审核」发布成一个标准 MCP Server：6 个只读工具，任何 MCP 客户端都能接。**

[![Python](https://img.shields.io/badge/python-3.12-blue)]()
[![deps](https://img.shields.io/badge/dependencies-0-brightgreen)]()
[![tests](https://img.shields.io/badge/tests-82%20passed-brightgreen)]()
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

## 30 秒接入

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

同一批意图、同一个模型（deepseek-chat，temperature=0），**只改 `description` 字段**：

| 意图集 | v0 无描述 | v1 名词解释 | v2 使用说明 |
|---|---:|---:|---:|
| 基准集（50 条，意图明确） | 100% | 98% | 100% |
| 难例集（28 条，意图模糊） | **64.3%** | **75.0%** | 71.4% |

**结论（与最初假设相反）**：

1. 基准集三档都在天花板——工具名本身已经把语义说清楚，**这套意图测不出描述质量**；
2. 难例集上"有没有描述"是可测的（+10.7pt）；
3. 但"描述写得多细"测不出差别（75.0% → 71.4%，28 条里差 1 条）——
   **描述的价值在"从无到有"，不在"从简到繁"**。

详细过程见 [工具描述评测](docs/工具描述评测.md)，包含 5 轮迭代和两次自我推翻。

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

# 3) 描述评测（需要 LLM_API_KEY；--dry-run 只验证链路）
PYTHONPATH=src python eval/run_eval.py --dry-run
```

## 局限（诚实版）

| 局限 | 说明 |
|---|---|
| 业务判定是精简版 | 7 条检查，完整版 15 类在 SpendGuard |
| 发票查验是 mock | 真实实现应接税务接口 |
| 只有 stdio 传输 | HTTP 传输（Streamable HTTP）未实现 |
| 意图集自建 | 50 + 28 条，不代表线上分布；难例集仅 28 条，统计功效不足 |
| 只测了一个模型 | 换弱模型结论可能相反——这是最值得补的实验 |

## License

MIT
