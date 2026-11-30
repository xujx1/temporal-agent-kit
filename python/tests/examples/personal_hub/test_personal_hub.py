import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from pathlib import Path

import httpx
import pytest
from temporalio import workflow
from temporalio.exceptions import ApplicationError
from temporalio.testing import ActivityEnvironment, WorkflowEnvironment
from temporalio.worker.workflow_sandbox import SandboxedWorkflowRunner
from temporalio.workflow import _Definition

from examples.personal_hub import activities, worker
from examples.personal_hub.workflow import DocumentReport, DocumentWorkflow, ReviewReply
from examples.personal_hub.worker import make_worker
from temporal_agent_kit import agent
from temporal_agent_kit.agent_protocol import TextMessage
from temporal_agent_kit.agent_workflow import AgentToolContext, AgentWorkflowRunner
from temporal_agent_kit.plugin import AgentKitPlugin
from temporal_agent_kit.stream_context import TurnStreamContext
from temporal_agent_kit.agent_schema import agent_schema
from temporal_agent_kit.web import create_agent_kit_app, load_registrations


@pytest.mark.parametrize("config,expected", [
    ({}, "localhost:7233"), ({"target_host": "temporal.test:7233"}, "temporal.test:7233"),
])
async def test_worker_connection_address(monkeypatch, config, expected):
    monkeypatch.setattr(worker.ClientConfig, "load_client_connect_config", lambda: config.copy())
    connect = AsyncMock()
    monkeypatch.setattr(worker.Client, "connect", connect)
    run = AsyncMock()
    monkeypatch.setattr(worker, "make_worker", lambda client: SimpleNamespace(run=run))
    await worker.main()
    assert connect.await_args.kwargs["target_host"] == expected
    run.assert_awaited_once()


@pytest.fixture
def backend(monkeypatch):
    for name, value in {
        "OPENAI_MODEL": "test-model", "OPENAI_API_KEY": "test-model-key", "OPENAI_BASE_URL": "https://model.test/v1",
        "LANGFUSE_PUBLIC_KEY": "test-public", "LANGFUSE_SECRET_KEY": "test-secret",
        "LANGFUSE_BASE_URL": "https://observability.test", "LANGFUSE_CAPTURE_REVIEW_CONTENT": "false",
    }.items():
        monkeypatch.setenv(name, value)
    spans = []

    async def send(transport, request):
        body = json.loads(request.content)
        if request.url.host == "observability.test":
            assert request.url.path == "/api/public/otel/v1/traces"
            assert request.headers["x-langfuse-ingestion-version"] == "4"
            spans.extend(body["resourceSpans"][0]["scopeSpans"][0]["spans"])
            return httpx.Response(200, json={})
        assert request.url == "https://model.test/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer test-model-key"
        assert body["model"] == "test-model"
        if body["messages"][-1]["role"] == "tool":
            assert "破损照片" in body["messages"][-1]["content"]
            message = {"content": "请通过订单客服联系并提供破损照片。"}
            reason = "stop"
        else:
            assert body["tools"][0]["function"]["parameters"]["additionalProperties"] is False
            message = {"tool_calls": [{"id": "test-call", "type": "function", "function": {
                "name": "lookup_policy", "arguments": json.dumps({"topic": "damaged"})}}]}
            reason = "tool_calls"
        return httpx.Response(200, json={"model": body["model"], "choices": [
            {"message": message, "finish_reason": reason}], "usage": {"prompt_tokens": 15, "completion_tokens": 7}})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    return spans


async def test_registry_and_sandbox():
    registry = load_registrations(Path("python/examples/personal_hub/agents.toml"))
    for cls, registration in zip((ReviewReply, DocumentReport), registry, strict=True):
        assert registration.schema_document == agent_schema(cls)
    for cls in (ReviewReply, DocumentReport, DocumentWorkflow):
        SandboxedWorkflowRunner().prepare_workflow(_Definition.must_from_class(cls))


async def test_document_retry_and_input_bounds(tmp_path, monkeypatch):
    monkeypatch.setenv("PERSONAL_HUB_DATA", str(tmp_path))
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "sample.txt").write_text(" A\nA\nB\n", encoding="utf-8")
    text = await activities.read_document("sample.txt")
    report = await activities.organize_document(text)
    path = await activities.save_report(report)
    assert await activities.save_report(report) == path
    assert list((tmp_path / "reports").iterdir()) == [Path(path)]
    assert Path(path).read_text() == "# 资料整理\n\n- A\n- B\n"
    (inbox / "link.txt").symlink_to(path)
    (inbox / "large.txt").write_bytes(b"x" * 65537)
    for filename in ("../outside.txt", "missing.md", "link.txt", "large.txt"):
        with pytest.raises(ApplicationError) as exc:
            await activities.read_document(filename)
        assert exc.value.non_retryable


async def test_model_activity_and_observation(backend):
    skill = await activities.load_review_skill()
    request = {"messages": [{"role": "user", "content": "customer text"}], "model": skill.model,
               "release": skill.release, "tool_choice": "required", "message_id": "m1"}
    result = await ActivityEnvironment().run(activities.model_turn, request)
    assert result["tool_calls"][0]["function"]["name"] == "lookup_policy"
    (span,) = backend
    attrs = {entry["key"]: entry["value"] for entry in span["attributes"]}
    assert attrs["langfuse.observation.type"] == {"stringValue": "generation"}
    assert attrs["gen_ai.usage.input_tokens"] == {"intValue": "15"}
    assert attrs["gen_ai.usage.output_tokens"] == {"intValue": "7"}
    assert attrs["message.id"] == {"stringValue": "m1"}
    assert int(span["endTimeUnixNano"]) >= int(span["startTimeUnixNano"])
    assert "customer text" not in json.dumps(span)


async def test_opt_in_to_capture_and_failed_generation(backend, monkeypatch):
    monkeypatch.setenv("LANGFUSE_CAPTURE_REVIEW_CONTENT", "true")
    handler = httpx.AsyncHTTPTransport.handle_async_request

    async def reject_model(transport, request):
        if request.url.host == "model.test":
            return httpx.Response(401)
        return await handler(transport, request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reject_model)
    request = {"model": "test-model", "release": "v1", "message_id": "m1", "tool_choice": "required",
               "messages": [{"role": "user", "content": "synthetic review"}]}
    with pytest.raises(httpx.HTTPStatusError):
        await ActivityEnvironment().run(activities.model_turn, request)
    (span,) = backend
    assert span["status"] == {"code": 2, "message": "HTTPStatusError"}
    assert "synthetic review" in json.dumps(span)
    assert "test-model-key" not in json.dumps(span)


async def test_collector_failure_does_not_repeat_model_call(backend, monkeypatch, caplog):
    handler = httpx.AsyncHTTPTransport.handle_async_request
    count = 0

    async def send(transport, request):
        nonlocal count
        if request.url.host == "observability.test":
            return httpx.Response(503)
        count += 1
        return await handler(transport, request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    request = {"model": "test-model", "release": "v1", "message_id": "m1", "tool_choice": "required",
               "messages": [{"role": "user", "content": "test"}]}
    result = await ActivityEnvironment().run(activities.model_turn, request)
    assert result["tool_calls"] and count == 1
    assert "Langfuse export failed" in caplog.text


async def test_review_loop_and_tool_activity(backend, monkeypatch):
    # Exercise both production model turns and the registered tool body without a service.
    env = ActivityEnvironment()
    ctx = TurnStreamContext(agent_id="review", turn_number=1, turn_id="turn", message_id="message")
    publisher = Mock()

    @asynccontextmanager
    async def publish_from_activity(_context):
        yield publisher

    async def execute(fn, *args, **options):
        return await env.run(fn, *args)

    async def run_tool(call_id, fn, topic):
        tool_context = AgentToolContext(stream_context=ctx, tool_id=call_id)
        return await env.run(agent.tool_activity(fn), topic, tool_context)

    monkeypatch.setattr(workflow, "execute_activity", execute)
    monkeypatch.setattr(workflow, "uuid4", lambda: "test-tool-id")
    monkeypatch.setattr(AgentWorkflowRunner, "publisher_from_activity", publish_from_activity)
    instance = object.__new__(ReviewReply)
    instance._runner = SimpleNamespace(current_stream_context=ctx, publish=publisher.publish, run_tool=run_tool)
    result = await instance.ask(TextMessage(text="包装破损"))
    assert "破损照片" in result.text
    assert len(backend) == 2 and backend[0]["traceId"] == backend[1]["traceId"]
    assert [c.args[0].type for c in publisher.publish.call_args_list] == [
        "model_interaction_started", "model_interaction_ended", "tool_start", "tool_end",
        "model_interaction_started", "model_interaction_ended",
    ]


async def test_sessions_e2e(tmp_path, monkeypatch, backend):
    """Real dev server, production worker and ASGI routes; only model and collector HTTP are simulated."""
    monkeypatch.setenv("PERSONAL_HUB_DATA", str(tmp_path))
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "notes.md").write_text("alpha\nalpha\nbeta\n")
    plugins = [AgentKitPlugin(tools=[activities.lookup_policy])]
    async with await WorkflowEnvironment.start_local(plugins=plugins) as env:
        monkeypatch.setenv("TEMPORAL_ADDRESS", env.client.service_client.config.target_host)
        monkeypatch.setenv("TEMPORAL_NAMESPACE", env.client.namespace)
        monkeypatch.setenv("TEMPORAL_CONFIG_FILE", str(tmp_path / "empty.toml"))
        monkeypatch.delenv("TEMPORAL_PROFILE", raising=False)
        app = create_agent_kit_app(registrations=load_registrations(Path("python/examples/personal_hub/agents.toml")))
        async with make_worker(env.client), app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client, asyncio.timeout(120):
            for agent, text in (("ReviewReplyV1", "运输破损"), ("DocumentReportV1", "notes.md")):
                start = await client.post("/api/sessions", json={"agent_workflow_type": agent})
                sid = start.raise_for_status().json()["workflow_id"]
                message = {"session_id": sid, "request_id": "one", "message": {"type": "ask", "payload": {"text": text}}}
                sent = await client.post("/api/messages", json=message)
                mid = sent.raise_for_status().json()["message_id"]
                attached = await client.get("/api/attach", params={"session_id": sid})
                events = [json.loads(line[5:]) for line in attached.raise_for_status().text.splitlines()
                          if line.startswith("data:")]
                replies = [e["output"]["text"] for e in events if e.get("message_id") == mid and e["type"] == "message_handler_end"]
                assert len(replies) == 1
                if agent == "ReviewReplyV1":
                    assert any(e["type"] == "tool_end" for e in events)
                    assert "破损照片" in replies[0]
                    assert len(backend) == 2 and backend[0]["traceId"] == backend[1]["traceId"]
                else:
                    assert "# 资料整理\n\n- alpha\n- beta\n" in replies[0]
                    (artifact,) = (tmp_path / "reports").iterdir()
                    assert artifact.read_text() in replies[0]
                    assert any(e["type"] == "state_patch" for e in events)
                (await client.post(f"/api/sessions/{sid}/close")).raise_for_status()
