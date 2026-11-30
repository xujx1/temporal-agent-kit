# VOC Skill 合成评测

在业务 Agent 控制台新建会话，选择 **VOC Skill 评测（合成）**。所有用例、规则与模型响应均为合成测试夹具，可以离线运行。

| 输入 | 结果 |
|---|---|
| 版本 | 查看 v1 与 v2 当前打包的打标指令 |
| AA | 以相同 v1 独立运行两臂，检查评分、配对和逐例翻转 |
| AB | 对同一批六条合成评价分别回放 v1、v2 的模型响应，列出人工答案、两臂预测和原文证据 |
| 最近 | 列出最近完成的十个实验，复制查询命令即可在当前会话查看 |
| 报告 voc-eval-… | 读取指定实验的完整报告。可从新会话查询已关闭会话发起的实验 |

从仓库根目录运行。已有本地 Temporal 服务时，从第二步开始。

```sh
just temporal
just dev voc_eval
```

打开 <http://localhost:8000>。回归测试目标为 `bazel test //python/tests/examples/voc_eval:test_voc_eval`。

## 证据与恢复

实验开始时将数据集、Prompt、渠道标签清单和固定响应读入 Temporal 历史。每一臂在独立子 Workflow 中调用本地标签查询函数，按完整请求摘要查找预置响应，验证返回标签和原文证据。改动 Prompt、原文或候选顺序后，需要提供对应请求的新响应。人工答案只交给评分器。夹具分数用于检验实验流程；真实模型和 Langfuse 不参与本试点。

实验 ID 对应已完成的 Temporal 实验 Workflow。报告查询从该 Workflow 的完成结果取齐两臂预测和参考答案，再校验本机 SQLite 索引。恢复到旧备份时，缺少的报告会在查询时重建；索引冲突会中止查询。历史过期或不可读取时无法用此方式恢复。SQLite 位于 `PERSONAL_HUB_DATA` 目录，默认使用 `~/.personal-agent-hub`。此实现的恢复范围是本地合成报告，尚未接入付费调用、远端导出或生产发布。

## 真实商品评价与 Langfuse

在本机控制台选 **VOC 商品打标评测**。Agent 详情列出每次实验、两版命中率和可打开的 Session。发送 `AB 1 2` 会从 Langfuse 取 Prompt 的指定版本和 Dataset Item，通过同一 Agent 创建两个执行 Session，调用上传 VOC 项目的 `request_integrated_output`。每个 Session 独立跑完整数据集。发送「比较」可从新会话读取全部已完成的实验。

Agent、Skill、Prompt、Dataset 和评分名称在 `scripts/voc_product_skill.json` 配置。云端 Dataset 仅保存匿名引用。评价、人工标签和预测内容保存在本机，逐条比较 HIT 集合与人工标签集合，向 Langfuse 写入 0/1 和调用元数据。云端按样本关联 generation、Prompt 版本、实验和评分。完成云端逐项核对后，Worker 将结果投影到 Agent 详情。

本机运行需已启动控制台和 Temporal，配置模型网关与 Langfuse 凭据，并提供上传的 VOC Python 项目及已审定的样本目录。目录中需要 `inputs.json`、`local-gold.json`、`tags.json`、`leaves.json`、`A.txt`、`B.txt`。在仓库根目录、加载这些环境变量后执行：

```sh
export PYTHONPATH="$PWD/python:$PWD/scripts:/Users/xu/Downloads/voc/src"
export VOC_EVAL_SOURCE="$HOME/.personal-agent-hub/voc-live-20261130-220534"
/tmp/personal-hub-build/venv/bin/python scripts/voc_langfuse.py "$VOC_EVAL_SOURCE"
/tmp/personal-hub-build/venv/bin/python scripts/voc_skill_agent.py
```

实验文件在 `PERSONAL_HUB_DATA/voc-product-evaluation/<实验 UUID>`，其中 `PERSONAL_HUB_DATA` 默认是 `~/.personal-agent-hub`。推理已完成而云端导出失败时，发送 `同步 <实验 UUID>` 可从落盘响应重建两组 Run 和 Scores。确定性的记录 ID 使重复同步复用原记录。已发送但结果未知的推理请求保留 intent 供排查，系统不会自动重发。此入口目前手动选版本发起，修改 Langfuse Prompt 后可在同一个 Agent 中输入新的版本号。

若某条推理在连接阶段中断，发送 `恢复 <实验 UUID>`。已落盘的样本直接复用，完整的版本跳过，仅缺失样本回到原执行 Session。对于已经获得发送权而无法确认网关是否收到的请求，保留原始凭据供人工对账。Agent 注册记录的 `schema.x-skills` 可供其他界面读取 Skill、实验、版本、Session、分子和分母。

## 从业务控制台接入另一个 Agent

业务评测服务复用 SDK 的注册、会话、消息和事件接口。注册文件描述工作流和任务队列，部署对应的 Worker 后才能执行任务。在已安装项目依赖、已构建控制台且 Temporal 已启动的环境中，加载与 Worker 相同的 `PERSONAL_HUB_DATA`、模型和 Langfuse 配置。以下命令从仓库根目录启动本机业务控制台。

```sh
export PYTHONPATH="$PWD/python:$PWD/scripts:${PYTHONPATH:-}"
python scripts/evaluation_server.py
```

1. 在「新建会话 → Add agents」的「Skill 与评测数据」区选择数据集 Excel，填写注册信息并点「注册并预览文件」。已有 Agent 可在「配置评估」中导入数据集。
2. 在 Langfuse Skills 中维护 `SKILL.md` 并发布版本。在业务控制台选择「托管 Skill」，把已发布的 Skill 关联到本地 Agent 的执行适配器，按数字版本发起 A/B。此执行器将根 `SKILL.md` 注入现有工作流，工具由本地 Worker 提供；含附属文件的版本需要额外的文件加载适配器。老实验仍可使用原有 Prompt 绑定。
3. 数据集工作表首行放列名，例如「评价」「人工标签」。大工作簿可指定表头行和首条数据行，每次最多预览 500 行。在预览中将两列分别映射为输入和期望输出，再保存样本。支持 Excel `.xlsx`、CSV 和 JSON。工作簿在浏览器内解析，所选样本和人工答案存于本机，远端 Dataset 只存匿名样本引用。重复导入相同数据集的同一输入会更新本机参考答案。
4. 选择本地执行适配器、指令来源、数据集和评分方式，指定两个版本后启动实验。每臂使用独立 Session 运行相同的样本快照。`label_exact` 比较完整标签集合，多个预期标签用中文分号分隔。`policy_reply` 检查回复非空且成功查询的售后主题集合与参考主题相符。`text_exact` 对去除首尾空白的回复做全文匹配。
5. 点击「查看评分与 Trace」在控制台核对逐项得分，打开调用明细可查看实际模型、提示词版本及起止时间。

Agent 详情和 Session 顶栏提供与当前工作流、会话对应的 HTTP 文档，可复制创建会话、提交消息、按消息 ID 读取 SSE、启动及恢复评测的请求。[评价回复 Agent 接入文档](http://127.0.0.1:8000/evaluation-guide?agent=review-reply-v1) · [OpenAPI](http://127.0.0.1:8000/docs)

当前版本面向单机，服务与 Worker 共享实验目录。新 Agent 的 Worker 需支持 `ask({text})` 并返回含 `text` 的结果。在注册 schema 的 `x-evaluation-adapters` 中按 Skill 声明 `skill_sha256` 和 `tool_sha256`。执行时从清单读取当前臂的 Prompt 和模型，校验已加载代码与工具的指纹，并在对应实验目录写入 `pin-A.json` 或 `pin-B.json`。可参照 `python/examples/personal_hub/evaluation.py`。基础执行器导出带得分的样本 Trace，模型级 Generation 需要接入对应 Worker 的调用回执。当前已为「评价回复」与「VOC 商品打标评测」接好这条链路。
