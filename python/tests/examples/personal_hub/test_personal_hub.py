import asyncio
import hashlib
import json
from contextlib import asynccontextmanager
from dataclasses import replace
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

from examples.personal_hub import activities, evaluation, worker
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
        assert body["model"] in {"test-model", "provider/test-model"}
        if body["messages"][-1]["role"] == "tool":
            assert "破损照片" in body["messages"][-1]["content"]
            message = {"content": "请通过订单客服联系并提供破损照片。"}
            reason = "stop"
        else:
            assert body["tools"][0]["function"]["parameters"]["additionalProperties"] is False
            message = {"tool_calls": [{"id": "test-call", "type": "function", "function": {
                "name": "lookup_policy", "arguments": json.dumps({"topic": "damaged"})}}]}
            reason = "tool_calls"
        return httpx.Response(200, json={"id": "provider-response-id", "model": body["model"], "choices": [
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
        if fn is activities.model_turn:
            assert options["retry_policy"].maximum_attempts == 1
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



@pytest.fixture
def evaluation_run(tmp_path, monkeypatch):
    monkeypatch.setenv("PERSONAL_HUB_DATA", str(tmp_path))
    run = "b74397d2-6c7d-42cb-98bd-e0bf3f2d134d"
    folder = tmp_path / "evaluation-studio" / "runs" / run
    folder.mkdir(parents=True)
    prompts = [{"version": v, "text": text, "sha256": hashlib.sha256(text.encode()).hexdigest()}
               for v, text in [(4, "First draft"), (6, "Second draft")]]
    manifest = {
        "agent": "review-reply-v1", "skill": "review-reply", "prompt": "shop-reply", "model": "test-model",
        **evaluation.review_fingerprints(), "prompts": prompts, "versions": [4, 6], "dataset_id": "dataset",
        "arms": [{"arm": arm, "session": f"eval-{run}-{arm}", "experiment": f"experiment-{arm}",
                  "experiment_name": f"Draft {arm}"} for arm in ("A", "B")],
        "items": [{"id": "item", "input": "运输破损", "expected": "damaged", "version": "2026-11-30"}],
    }
    (folder / "manifest.json").write_text(json.dumps(manifest))
    return folder, manifest


@pytest.mark.parametrize("upstream_failure", [False, True])
async def test_coordinator_owns_generation_export(evaluation_run, backend, monkeypatch, upstream_failure):
    folder, manifest = evaluation_run
    manifest.update(export_generations="coordinator", model="provider/test-model")
    (folder / "manifest.json").write_text(json.dumps(manifest))
    env = ActivityEnvironment()
    env.info = replace(env.info, workflow_id=manifest["arms"][0]["session"])
    request = {"model": manifest["model"], "release": manifest["agent"], "message_id": "message-A",
               "tool_choice": "required", "messages": [{"role": "system", "content": manifest["prompts"][0]["text"]},
               {"role": "user", "content": manifest["items"][0]["input"]}]}
    transport_init = httpx.AsyncHTTPTransport.__init__
    transports = []

    def initialize_transport(self, *args, **kwargs):
        transports.append(kwargs.get("retries", 0))
        transport_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "__init__", initialize_transport)
    if upstream_failure:
        provider = AsyncMock(return_value=httpx.Response(503))
        monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", provider)
        with pytest.raises(httpx.HTTPStatusError):
            await env.run(activities.model_turn, request)
        provider.assert_awaited_once()
    else:
        reply = await env.run(activities.model_turn, request)
        assert reply["tool_calls"]
    assert transports == [2]
    assert not backend
    record, = evaluation.read_review_evidence(folder, "A", "message-A")
    assert record["model"] == "provider/test-model"
    if upstream_failure:
        assert record["error"] == "HTTPStatusError" and record["provider_id"] is None
    else:
        assert record["error"] is None and record["provider_id"] == "provider-response-id"
        assert record["provider_model"] == "provider/test-model"
        assert record["usage"]["prompt_tokens"] == 15


@pytest.mark.parametrize("corruption", ["skill_sha256", "tool_sha256", "session", "prompt", "version"])
def test_invalid_evaluation_fails_before_inference(evaluation_run, tmp_path, corruption):
    folder, manifest = evaluation_run
    session = manifest["arms"][0]["session"]
    if corruption == "session":
        manifest["arms"][0]["session"] = "other-session"
    elif corruption == "prompt":
        manifest["prompts"][0]["text"] = "changed"
    elif corruption == "version":
        manifest["versions"][0] = 7
    else:
        manifest[corruption] = "0" * 64
    (folder / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError):
        evaluation.load_review_pin(tmp_path, session, evaluation.review_fingerprints())
    assert not (folder / "pin-A.json").exists()
    assert evaluation.load_review_pin(tmp_path, "eval-test-A", evaluation.review_fingerprints()) is None


async def test_sessions_e2e(tmp_path, monkeypatch, backend, evaluation_run):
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
            folder, manifest = evaluation_run
            for agent, text, arm in (("ReviewReplyV1", "运输破损", None), ("DocumentReportV1", "notes.md", None),
                                     ("ReviewReplyV1", "运输破损", "A"), ("ReviewReplyV1", "运输破损", "B")):
                start_args = {"agent_workflow_type": agent}
                if arm:
                    monkeypatch.setenv("OPENAI_MODEL", "wrong-for-evaluation")
                    monkeypatch.setenv("LANGFUSE_CAPTURE_REVIEW_CONTENT", "true")
                    start_args["session_id"] = f"eval-{folder.name}-{arm}"
                backend.clear()
                start = await client.post("/api/sessions", json=start_args)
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
                    tool_start, = [e for e in events if e.get("message_id") == mid and e["type"] == "tool_start"]
                    tool_end, = [e for e in events if e.get("message_id") == mid and e["type"] == "tool_end"]
                    assert tool_start["tool_name"] == tool_end["tool_name"] == "lookup_policy"
                    assert tool_start["tool_input"] == {"topic": "damaged"}
                    assert tool_start["tool_id"] == tool_end["tool_id"] and "破损照片" in tool_end["tool_output"]
                    assert "破损照片" in replies[0]
                    assert len(backend) == 2 and backend[0]["traceId"] == backend[1]["traceId"]
                    if arm:
                        index = ("A", "B").index(arm)
                        receipt = json.loads((folder / f"pin-{arm}.json").read_text())
                        assert receipt["prompt_sha256"] == manifest["prompts"][index]["sha256"]
                        assert receipt["version"] == manifest["versions"][index]
                        entries = evaluation.read_review_evidence(folder, arm, mid)
                        assert len(entries) == 2
                        assert all(e["model"] == "test-model" and e["error"] is None for e in entries)
                        assert all(e["usage"]["prompt_tokens"] == 15 for e in entries)
                        assert all(e["trace_id"] == backend[0]["traceId"] for e in entries)
                        for span in backend:
                            attrs = {e["key"]: e["value"] for e in span["attributes"]}
                            assert attrs["langfuse.observation.prompt.version"] == {"intValue": str(receipt["version"])}
                            assert attrs["langfuse.experiment.item.id"] == {"stringValue": "item"}
                            assert "langfuse.observation.input" not in attrs
                            assert span["parentSpanId"] == hashlib.sha256((span["traceId"] + "-item").encode()).hexdigest()[:16]
                else:
                    assert "# 资料整理\n\n- alpha\n- beta\n" in replies[0]
                    (artifact,) = (tmp_path / "reports").iterdir()
                    assert artifact.read_text() in replies[0]
                    assert any(e["type"] == "state_patch" for e in events)
                (await client.post(f"/api/sessions/{sid}/close")).raise_for_status()
