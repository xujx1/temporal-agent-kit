"""Two versioned Agent Kit entry points hosted on a shared release queue."""

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.contrib.workflow_streams import WorkflowStream
from temporalio.exceptions import ApplicationError

with workflow.unsafe.imports_passed_through():
    from temporal_agent_kit.state import AgentState
    from temporal_agent_kit import agent
    from temporal_agent_kit.agent_protocol import AgentConfig, TextMessage, TextReply, ToolApprovalPolicy
    from temporal_agent_kit.agent_protocol.events import ModelInteractionEnded, ModelInteractionStarted
    from temporal_agent_kit.agent_workflow import AgentWorkflowRunner
    from examples.personal_hub import activities


QUEUE = "personal-hub-v1"
LOCAL_STEP = {"start_to_close_timeout": timedelta(seconds=20), "retry_policy": RetryPolicy(maximum_attempts=3)}


@agent.defn(name="ReviewReplyV1")
class ReviewReply:
    @agent.init
    def __init__(self, config: AgentConfig) -> None:
        self._runner = AgentWorkflowRunner(
            config,
            stream=WorkflowStream(),
            approval_policy_default=ToolApprovalPolicy.allow_inherently_safe(),
        )

    @agent.accepts
    async def ask(self, message: TextMessage) -> TextReply:
        """输入一条客户评价，生成供人工审核的回复草稿。"""
        if not message.text.strip() or len(message.text) > 8000:
            raise ApplicationError("Review must contain 1 to 8000 characters")
        skill = await workflow.execute_activity(activities.load_review_skill, **LOCAL_STEP)
        messages = [{"role": "system", "content": skill.instructions}, {"role": "user", "content": message.text}]
        calls = 0
        for turn in range(skill.max_model_calls):
            choice = "required" if turn == 0 else "auto"
            if calls >= skill.max_tool_calls or turn == skill.max_model_calls - 1:
                choice = "none"
            request = {
                "messages": messages,
                "model": skill.model,
                "release": skill.release,
                "tool_choice": choice,
                "message_id": self._runner.current_stream_context.message_id,
            }
            self._runner.publish(ModelInteractionStarted(model=skill.model))
            try:
                reply = await workflow.execute_activity(
                    activities.model_turn,
                    request,
                    start_to_close_timeout=timedelta(seconds=90),
                    retry_policy=RetryPolicy(maximum_attempts=1),
                )
            finally:
                self._runner.publish(ModelInteractionEnded(model=skill.model))
            tools = reply.get("tool_calls", [])
            if not tools:
                if not calls or not isinstance(reply["content"], str) or not reply["content"].strip():
                    raise ApplicationError("Expected a policy lookup followed by a reply")
                return TextReply(text=reply["content"])
            if choice == "none" or calls + len(tools) > skill.max_tool_calls:
                raise ApplicationError("Tool budget exceeded")
            messages.append(reply)
            for call in tools:
                fn = call["function"]
                if call["type"] != "function" or fn["name"] not in skill.tools:
                    raise ApplicationError("Unknown tool")
                query = activities.PolicyQuery.model_validate_json(fn["arguments"])
                policy = await self._runner.run_tool(str(workflow.uuid4()), activities.lookup_policy, query.topic)
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": policy})
                calls += 1
        raise ApplicationError("Model budget exceeded")


class ReportProgress(AgentState):
    workflow_id: str = ""
    stage: str = ""


@workflow.defn(name="PersonalDocumentWorkflowV1")
class DocumentWorkflow:
    @workflow.run
    async def run(self, filename: str) -> str:
        parent = workflow.info().parent
        handle = workflow.get_external_workflow_handle(parent.workflow_id, run_id=parent.run_id)
        await handle.signal("document_stage", "读取资料")
        text = await workflow.execute_activity(activities.read_document, filename, **LOCAL_STEP)
        await handle.signal("document_stage", "整理条目")
        report = await workflow.execute_activity(activities.organize_document, text, **LOCAL_STEP)
        await handle.signal("document_stage", "写入文件")
        path = await workflow.execute_activity(activities.save_report, report, **LOCAL_STEP)
        return f"{report}\n文件位置：{path}"


@agent.defn(name="DocumentReportV1")
class DocumentReport:
    progress = agent.state(ReportProgress)

    @agent.init
    def __init__(self, config: AgentConfig) -> None:
        self._runner = AgentWorkflowRunner(
            config,
            stream=WorkflowStream(),
            approval_policy_default=ToolApprovalPolicy.allow_inherently_safe(),
        )

    @workflow.signal(name="document_stage")
    def document_stage(self, stage: str) -> None:
        with self.progress.mutate() as draft:
            draft.stage = stage

    @agent.accepts
    async def ask(self, message: TextMessage) -> TextReply:
        """输入收件目录中的 UTF-8 文本文件名，整理后保存为 Markdown 报告。"""
        child_id = f"personal-report-{self._runner.current_stream_context.message_id}"
        with self.progress.mutate() as draft:
            draft.workflow_id = child_id
            draft.stage = "开始"
        try:
            result = await workflow.execute_child_workflow(DocumentWorkflow.run, message.text.strip(), id=child_id)
        except Exception:
            self.document_stage("未完成")
            raise
        self.document_stage("完成")
        return TextReply(text=result)
