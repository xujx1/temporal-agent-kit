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
    def test_managed_instructions_pin_root_and_reject_missing_file_support(self):
        text = "# 回复规则"
        root = {"path": "SKILL.md", "sha256Hash": runs.digest(text), "content": text}
        skill = {"text": text, "files": [root]}
        binding = {"prompt": "reply", "instruction_source": "skill"}
        with patch.object(runs, "load_managed_skill", return_value=skill) as load:
            pin = runs.pin_instructions(None, binding, 3)
            load.assert_called_once_with(None, "reply", 3)
            self.assertEqual((pin["sha256"], pin["text"], pin["version"]), (root["sha256Hash"], text, 3))
            self.assertEqual(pin["files"], [{"path": "SKILL.md", "sha256Hash": root["sha256Hash"]}])
            skill["files"].append({"path": "resources/rules.md"})
            with self.assertRaisesRegex(ValueError, "附属文件"):
                runs.pin_instructions(None, binding, 3)

    def test_selected_binding_checks_source_even_when_names_match(self):
        req = runs.RunRequest(
            agent="a", skill="s", dataset="d", versions=[1, 2], prompt="shared", instruction_source="skill"
        )
        with self.assertRaises(runs.HTTPException) as exc:
            runs.check_selected_binding(req, {"prompt": "shared"})
        self.assertEqual(exc.exception.status_code, 409)
        runs.check_selected_binding(req, {"prompt": "shared", "instruction_source": "skill"})

    def test_trace_details_are_local_to_the_experiment(self):
        run_id = uuid.uuid4()
        arm = {"session": "eval-A", "items": {"item": ["trace1", "score", 1]}}
        obs = {
            "traceId": "trace1",
            "name": "tag.model",
            "model": "test-model",
            "startTime": "2026-11-30",
            "promptName": "rules",
            "promptVersion": 2,
        }
        with (
            patch.object(pages, "local_evidence", return_value=("a", "s", "d", "m", [arm])),
            patch.object(pages, "cloud"),
            patch.object(pages, "fetch", return_value={"data": [obs]}) as lookup,
        ):
            with self.assertRaises(pages.HTTPException):
                pages.trace_page(run_id, "unrelated")
            lookup.assert_not_called()
            body = pages.trace_page(run_id, "trace1").body.decode()
            self.assertIn("rules v2", body)
            self.assertIn("test-model", body)
            self.assertNotIn("langfuse", body.lower())
            self.assertNotIn('href="https:', body)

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
        self.assertEqual(
            [call.args[0] for call in api.call_args_list], ["/agents", "/agents/agent/registration"]
        )
        for field in (
            "classify",
            "Classify",
            "保存分类",
            "session-11",
            "/api/messages",
            "/api/attach",
            "/api/evaluations/managed-skills",
            "instruction_source",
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
