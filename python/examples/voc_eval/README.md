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
