import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import httpx

import skill_eval_pages as pages
import skill_eval_runs as runs


class EvalTests(unittest.TestCase):
    def test_session_guide_includes_registered_handler_and_selected_session(self):
        registration = {
            "schema": {"handlers": {"classify": {"description": "保存分类"}}, "init_data": {"type": "object"}}
        }
        with (
            patch.object(
                pages,
                "api",
                side_effect=[{"agents": [{"key": "agent", "workflow_type": "Classify"}]}, registration],
            ) as api,
            patch.object(pages, "session_state", return_value={"agent_workflow_type": "Classify"}),
            patch.object(pages, "list_bindings", return_value={"bindings": []}),
        ):
            body = pages.guide(session="session-11").body.decode()
        self.assertEqual([call.args[0] for call in api.call_args_list], ["/agents", "/agents/agent/registration"])
        for field in (
            "classify",
            "Classify",
            "保存分类",
            "session-11",
            "/api/messages",
            "/api/attach",
            "/resume",
            "/docs",
        ):
            self.assertIn(field, body)

    def test_policy_requires_completed_correct_tool_for_message(self):
        start = {
            "type": "tool_start",
            "tool_name": "lookup_policy",
            "tool_input": {"topic": "damaged"},
            "tool_id": "1",
        }
        end = {"type": "tool_end", "tool_name": "lookup_policy", "tool_output": "approved", "tool_id": "1"}
        self.assertEqual(runs.grade("policy_reply", "damaged", "draft", [start, end]), 1)
        self.assertEqual(runs.grade("policy_reply", "damaged", "draft", [start, {**end, "tool_id": "2"}]), 0)
        self.assertEqual(runs.grade("policy_reply", "delivery", "draft", [start, end]), 0)
        self.assertEqual(
            runs.grade("label_exact", "物流；包装", json.dumps({"hits": ["包装", "物流"]}), []), 1
        )

    def test_cloud_readback_uses_remote_values_and_marks_offline_snapshot(self):
        sample = {"i": ["t", "s", 1]}
        arm = {
            "arm": "A",
            "version": 1,
            "session": "sa",
            "experiment": "ea",
            "since": "2026-01-01T00:00:00Z",
            "verified_at": "2026-01-02T00:00:00Z",
            "items": sample,
        }
        with (
            patch.object(
                pages, "local_evidence", return_value=("agent", "skill", "dataset", "metric", [arm])
            ),
            patch.object(pages, "cloud"),
            patch.object(pages, "fetch", return_value={"data": []}),
            patch.object(pages, "cloud_scores", return_value={"i": ["t", "s", 0]}) as cloud_scores,
        ):
            r = pages.evidence(uuid.uuid4())["arms"][0]
            self.assertEqual((r["source"], r["hits"], r["matches"]), ("langfuse", 0, False))
            cloud_scores.side_effect = httpx.ConnectTimeout("offline")
            offline = pages.evidence(uuid.uuid4())["arms"][0]
            self.assertEqual(
                (offline["hits"], offline["source"], offline["matches"]), (1, "local_snapshot", None)
            )
            self.assertEqual(offline["checked_at"], arm["verified_at"])
            with patch.object(pages, "cloud", side_effect=KeyError("LANGFUSE_PUBLIC_KEY")):
                self.assertEqual(pages.evidence(uuid.uuid4())["arms"][0]["source"], "local_snapshot")

    def test_paged_readback_rejects_foreign_dataset(self):
        row = {
            "experimentId": "run",
            "experimentDatasetId": "D",
            "experimentItemId": "1",
            "traceId": "t",
            "scores": [{"name": "metric", "id": "s", "value": 1}],
        }
        with patch.object(
            runs,
            "fetch",
            side_effect=[
                {"data": [row], "meta": {"cursor": "next"}},
                {"data": [{**row, "experimentItemId": "2"}], "meta": {}},
            ],
        ) as get:
            self.assertEqual(set(runs.cloud_scores(None, "run", "D", "yesterday", "metric")), {"1", "2"})
            self.assertEqual(get.call_args.kwargs["cursor"], "next")
        with (
            patch.object(runs, "fetch", return_value={"data": [row], "meta": {}}),
            self.assertRaises(ValueError),
        ):
            runs.cloud_scores(None, "run", "other", "yesterday", "metric")

    def test_repeat_submission_same_key_does_not_create_new_run(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(runs, "runs_root", return_value=Path(tmp)),
            patch.object(runs, "schedule") as schedule,
            patch.object(runs, "get_binding", return_value={"prompt": "p"}),
        ):
            req = runs.RunRequest(agent="a", skill="s", dataset="d", versions=[1, 2], request_id=uuid.uuid4())
            self.assertEqual(runs.start(req)["id"], runs.start(req)["id"])
            self.assertEqual(schedule.call_count, 1)
            with self.assertRaises(runs.HTTPException) as failure:
                runs.start(req.model_copy(update={"versions": [2, 3]}))
            self.assertEqual(failure.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()
