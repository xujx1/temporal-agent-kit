import asyncio
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from examples.voc_eval.activities import index_report, load_snapshot, read_report, recent_experiments
from examples.voc_eval.evaluation import Experiment, evaluate, report
from examples.voc_eval.workflow import QUEUE, EvaluationAgent, SyntheticArm, SyntheticExperiment
from temporal_agent_kit.plugin import AgentKitPlugin
from temporal_agent_kit.web import create_agent_kit_app, load_registrations


async def test_paired_scoring_and_missing_evidence(tmp_path, monkeypatch):
    monkeypatch.setenv("PERSONAL_HUB_DATA", str(tmp_path))
    snapshot = await load_snapshot(["v1", "v2"])
    a = evaluate(snapshot.a, "arm-a")
    b = evaluate(snapshot.b, "arm-b")
    experiment = Experiment("experiment", snapshot.dataset_digest, snapshot.expected, a, b)
    assert "修正 2 条，退化 1 条，逐例翻转 3/6" in index_report(experiment)
    with pytest.raises(ValueError, match="conflicts"):
        index_report(replace(experiment, b=a))
    with pytest.raises(ValueError, match="Incomplete"):
        report(replace(experiment, a=replace(a, predictions={})))
    with pytest.raises(KeyError):
        evaluate(replace(snapshot.a, prompt="unrecorded revision"), "arm-a")


async def test_cross_session_after_database_restore(tmp_path, monkeypatch):
    monkeypatch.setenv("PERSONAL_HUB_DATA", str(tmp_path))
    registry = Path("python/examples/voc_eval/agents.toml")
    app = create_agent_kit_app(registrations=load_registrations(registry))
    async with await WorkflowEnvironment.start_local(plugins=[AgentKitPlugin()]) as env:
        monkeypatch.setenv("TEMPORAL_ADDRESS", env.client.service_client.config.target_host)
        monkeypatch.setenv("TEMPORAL_NAMESPACE", env.client.namespace)
        worker = Worker(env.client, task_queue=QUEUE,
                        workflows=[EvaluationAgent, SyntheticExperiment, SyntheticArm],
                        activities=[load_snapshot, read_report, recent_experiments])
        async with worker, app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client, asyncio.timeout(90):
            async def new_session(command):
                start = await client.post("/api/sessions", json={"agent_workflow_type": "VocSkillEvalV1"})
                session_id = start.raise_for_status().json()["workflow_id"]
                try:
                    receipt = await client.post("/api/messages", json={
                        "session_id": session_id, "message": {"type": "ask", "payload": {"text": command}}
                    })
                    mid = receipt.raise_for_status().json()["message_id"]
                    response = await client.get("/api/attach", params={"session_id": session_id})
                    events = [json.loads(s[5:]) for s in response.raise_for_status().text.splitlines()
                              if s.startswith("data:")]
                    return next(e["output"]["text"] for e in events
                                if e["type"] == "message_handler_end" and e["message_id"] == mid)
                finally:
                    (await client.post(f"/api/sessions/{session_id}/close")).raise_for_status()

            aa = await new_session("AA")
            assert "逐例翻转 0/6" in aa
            path = tmp_path / "voc-experiments.sqlite3"
            with closing(sqlite3.connect(path)) as db, closing(sqlite3.connect(":memory:")) as backup:
                db.backup(backup)
                ab = await new_session("AB")
                eid = re.search(r"voc-eval-[a-f0-9-]{36}", ab).group()
                assert "修正 2 条，退化 1 条" in ab
                completed = env.client.get_workflow_handle(eid)
                before = (await completed.describe()).history_length
                backup.backup(db)
                assert db.execute("SELECT COUNT(*) FROM reports WHERE id=?", (eid,)).fetchone() == (0,)
                assert await new_session("报告 " + eid) == ab
                assert (await completed.describe()).history_length == before
                assert db.execute("SELECT body FROM reports WHERE id=?", (eid,)).fetchone() == (ab,)
