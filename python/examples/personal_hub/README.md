# 私人 Agent 底座 · 第一阶段

同一个 Python Worker 提供两个入口，控制台和会话 API 使用仓库原有实现。两个入口的发布版本为 v1，队列为 `personal-hub-v1`。

| 控制台入口 | 输入与行为 | 结果 |
| --- | --- | --- |
| 评价回复 | 输入客户评价。Worker 加载 `review_reply/manifest.toml` 和 `SKILL.md`，模型选择规则主题并调用白名单中的 `lookup_policy`。清单限制每条消息的模型轮次和工具次数。 | 供人工审核的回复、模型调用事件和工具记录。每条评价独立处理。 |
| 资料整理 | 输入 `inbox` 中一个 UTF-8 编码的 `.txt` 或 `.md` 文件名，上限 64 KiB。子流程读取文件、去空行、按原顺序去重、写报告。 | 会话展示各步骤、报告全文和同机文件路径。报告按内容哈希命名并原子写入。 |

## 本地启动

使用仓库要求的 Python 3.11+、just、Bazelisk（命令名 bazel）和 Temporal CLI。在本目录的 `.env` 中配置以下变量，或在对应进程的环境里设置。该文件由 Git 忽略，仅供私人底座启动命令使用。

| 变量 | 用途 |
| --- | --- |
| `OPENAI_BASE_URL` | 兼容 OpenAI Chat Completions 的 API 根地址，带网关要求的版本前缀，例如 `https://api.openai.com/v1`。 |
| `OPENAI_MODEL`、`OPENAI_API_KEY` | 支持函数调用与 `tool_choice` 的模型及其调用凭据。模型位于独立 Activity。 |
| `LANGFUSE_BASE_URL` | 默认 `https://jp.cloud.langfuse.com`。 |
| `LANGFUSE_PUBLIC_KEY`、`LANGFUSE_SECRET_KEY` | Worker 发送 generation 及 E2E 查询该项目的凭据。两项均留空时只运行本地观测。 |
| `PERSONAL_HUB_DATA` | 可选，使用绝对路径。默认 `~/.personal-agent-hub`，收件目录为 `inbox/`，输出目录为 `reports/`。 |

在 `python/examples/personal_hub` 下分别运行以下三个命令，各占一个终端。已有兼容的本地 Temporal 服务时沿用现有服务。

```sh
just temporal
just server
just worker
```

打开 <http://127.0.0.1:8000>，新建会话并选择评价回复或资料整理。默认 Temporal 使用本机 7233 端口，新启动的开发服务将数据库保存到数据目录。此应用使用独立启动命令，控制台只监听本机。

## 观测和验证

每次模型请求产生一条 OTLP/HTTP generation，同一消息的多轮请求共用 trace ID。导出模型名、耗时、供应商返回的 token 用量、错误类型及会话/消息/运行标识。默认仅导出元数据。显式设置 `LANGFUSE_CAPTURE_REVIEW_CONTENT=true` 后，模型输入、输出和工具参数也会发送至该 Langfuse 项目。观测端不可用时 Worker 记录警告并保留模型调用结果，避免重复计费。

应用启动后运行 `just e2e`。它新建两个测试会话，检查会话事件流、真实模型的工具调用、资料整理的阶段顺序和报告内容，并通过 Langfuse Observations API 查询对应的 generation。测试使用合成评价和临时收件文件，完成后关闭会话，保留测试报告及 trace。运行 E2E 的进程与 Worker 应共享数据目录。命令成功后会输出可在 Langfuse 检索的 trace ID。

仓库回归测试从根目录执行 `bazel test //python/tests/examples/personal_hub:test_personal_hub`。其中会话集成测试启动独立 Temporal 开发服务，并在进程内模拟模型和 Langfuse 的 HTTP 响应。
