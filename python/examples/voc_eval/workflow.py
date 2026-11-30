"""Session entry point and immutable synthetic experiment executions."""

from datetime import timedelta
from uuid import UUID

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.contrib.workflow_streams import WorkflowStream

with workflow.unsafe.imports_passed_through():
    from examples.voc_eval.activities import load_snapshot, read_report, recent_experiments
    from examples.voc_eval.evaluation import ArmInput, ArmResult, Experiment, evaluate
    from temporal_agent_kit import agent
    from temporal_agent_kit.agent_protocol import AgentConfig, TextMessage, TextReply, ToolApprovalPolicy
    from temporal_agent_kit.agent_workflow import AgentWorkflowRunner


QUEUE = "voc-eval-synthetic-v1"
PREFIX = "voc-eval-"
STEP = {"start_to_close_timeout": timedelta(seconds=15), "retry_policy": RetryPolicy(maximum_attempts=2)}
HELP = "发送「最近」列出实验，发送「版本」比较当前规则，发送 AA 或 AB 开始固定响应评测；发送「报告 voc-eval-…」读取已有结果。"


@workflow.defn(failure_exception_types=[ValueError, KeyError])
class SyntheticArm:
    @workflow.run
    async def run(self, spec: ArmInput) -> ArmResult:
        return evaluate(spec, workflow.info().workflow_id)


@workflow.defn
class SyntheticExperiment:
    @workflow.run
    async def run(self, releases: list[str]) -> Experiment:
        snapshot = await workflow.execute_activity(load_snapshot, releases, **STEP)
        experiment_id = workflow.info().workflow_id
        a = await workflow.execute_child_workflow(SyntheticArm.run, snapshot.a, id=experiment_id + "-A")
        b = await workflow.execute_child_workflow(SyntheticArm.run, snapshot.b, id=experiment_id + "-B")
        return Experiment(experiment_id, snapshot.dataset_digest, snapshot.expected, a, b)


@agent.defn(name="VocSkillEvalV1")
class EvaluationAgent:
    @agent.init
    def __init__(self, config: AgentConfig) -> None:
        self._runner = AgentWorkflowRunner(
            config, stream=WorkflowStream(), approval_policy_default=ToolApprovalPolicy.allow_inherently_safe()
        )

    @agent.accepts
    async def ask(self, message: TextMessage) -> TextReply:
        """发送 AA 或 AB 开始合成评测，或发送「报告 实验ID」查看结果。"""
        command = message.text.strip()
        if command == "最近":
            return TextReply(text=await workflow.execute_activity(recent_experiments, **STEP))
        if command == "版本":
            snapshot = await workflow.execute_activity(load_snapshot, ["v1", "v2"], **STEP)
            return TextReply(text=f"当前合成 Skill 规则\n\nA（v1）：{snapshot.a.prompt}\n\nB（v2）：{snapshot.b.prompt}")
        if command.upper() in {"AA", "AB"}:
            releases = ["v1", "v1" if command.upper() == "AA" else "v2"]
            experiment_id = PREFIX + str(workflow.uuid4())
            await workflow.execute_child_workflow(SyntheticExperiment.run, releases, id=experiment_id)
        elif command.startswith("报告 "):
            experiment_id = command.split(maxsplit=1)[1].strip()
            try:
                uid = UUID(experiment_id.removeprefix(PREFIX))
            except ValueError:
                return TextReply(text=HELP)
            if experiment_id != PREFIX + str(uid):
                return TextReply(text=HELP)
        else:
            return TextReply(text=HELP)
        return TextReply(text=await workflow.execute_activity(read_report, experiment_id, **STEP))
