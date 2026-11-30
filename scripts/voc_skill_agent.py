"""Local worker for the VOC skill. Registry descriptions and chat use the same experiment history."""

import asyncio
import json
import os
import time
import uuid
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode
from urllib.request import urlopen

import httpx
from temporalio import activity, workflow
from temporalio.client import Client
from temporalio.common import RetryPolicy
from temporalio.contrib.workflow_streams import WorkflowStream
from temporalio.exceptions import ActivityError
from temporalio.worker import UnsandboxedWorkflowRunner, Worker

from personal_hub_e2e import API, api
from temporal_agent_kit import agent
from temporal_agent_kit.agent_protocol import AgentConfig, TextMessage, TextReply, ToolApprovalPolicy
from temporal_agent_kit.agent_schema import agent_schema
from temporal_agent_kit.plugin import AgentKitPlugin
from temporal_agent_kit.agent_workflow import AgentWorkflowRunner
from voc_langfuse import AGENT, DATASET, PROMPT, ROOT, SKILL, WORKFLOW, digest, freeze, read, save, uid

ONCE = RetryPolicy(maximum_attempts=1)
MODEL_SLOTS = asyncio.Semaphore(4)


def experiment(run):
    return ROOT / str(uuid.UUID(run))


def arm_session(run, arm):
    return "agent-session-" + uid(AGENT, run, arm)


def reports():
    paths = sorted(ROOT.glob("*/comparison.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    return [read(path) for path in paths]


def summary():
    lines = [f"Skill **{SKILL}** · Prompt **{PROMPT}** · Dataset **{DATASET}**",
             "发送「AB 1 2」用两个独立会话对比指定 Prompt 版本。发送「比较」查看已完成实验。"]
    for report in reports():
        lines += [f"**实验 {report['run'][:8]}** · 人工标签集合完全一致率"]
        for arm, row in report["arms"].items():
            count, total = row["hits"], row["total"]
            lines.append(f"- {arm} · Prompt v{row['version']} · {count}/{total}（{count/total:.1%}） · "
                         f"[打开 Session](/?s={row['session']})")
    return "\n\n".join(lines)


def register():
    schema = agent_schema(ProductAgent)
    schema["x-skills"] = [{"name": SKILL, "prompt": PROMPT, "dataset": DATASET,
        "experiments": [{"id": r["run"], "dataset_id": r["dataset"], "sessions": [
            {k: arm[k] for k in ("version", "prompt_sha256", "session", "experiment", "hits", "total")}
            for arm in r["arms"].values()]} for r in reports()]}]
    api("/agents", {"agents": [{"key": AGENT, "workflow_type": WORKFLOW, "task_queue": AGENT,
        "label": "VOC 商品打标评测", "description": "发送「AB 1 2」比较两个 Prompt 版本。发送「比较」查询已有实验。", "schema": schema}]})


@activity.defn
async def compare_history() -> str:
    return await asyncio.to_thread(summary)


@activity.defn
async def prepare(spec: dict) -> list[int]:
    folder = experiment(spec["run"])
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    await asyncio.to_thread(freeze, Path(os.environ["VOC_EVAL_SOURCE"]), spec["versions"], folder)
    return [item["case"] for item in read(folder / "manifest.json")["items"]]


def tag(folder, arm, k, info):
    from voc_agent.processing_current import request_integrated_output

    manifest = read(folder / "manifest.json")
    arm_version = manifest["versions"][arm]
    prompt = (folder / f"{arm}.txt").read_text()
    if digest(prompt) != arm_version["sha256"]:
        raise ValueError("Prompt digest mismatch")
    for name, checksum in manifest["files"].items():
        if digest((folder / name).read_text()) != checksum:
            raise ValueError("Frozen input changed: " + name)
    candidates = {r["process_id"]: r for r in read(folder / "inputs.json")}
    row = candidates[k]
    reference = uid(DATASET, digest(row["display_review_body"]), k)
    if not any(item["ref"] == reference and item["case"] == k for item in manifest["items"]):
        raise ValueError("Case differs from pinned dataset item")
    result_path = folder / f"{arm}-{k}.json"
    if result_path.exists():
        return int(read(result_path)["exact"])
    attempts = []
    model = os.environ["OPENAI_MODEL"]
    with httpx.Client(transport=httpx.HTTPTransport(retries=2), base_url=os.environ["OPENAI_BASE_URL"].rstrip("/") + "/",
                      headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]}, timeout=140) as client:
        def create(**request):
            number = len(attempts) + 1
            # An ambiguous send is never silently retried, including after Worker restart.
            with (folder / f"{arm}-{k}-{number}.intent").open("x") as journal:
                journal.write(digest(json.dumps(request, sort_keys=True)))
                journal.flush()
                os.fsync(journal.fileno())
            rec = {"start": time.time_ns(), "session": info.workflow_id, "model": model}
            try:
                response = client.post("chat/completions", json=request)
                response.raise_for_status()
                body = response.json()
                rec.update(provider_id=body["id"], model=body["model"], usage=body.get("usage") or {})
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
                    content=body["choices"][0]["message"]["content"]))])
            except (httpx.ConnectError, httpx.ConnectTimeout):
                # Transport failed while opening the connection, before any HTTP request body was sent.
                rec["not_sent"] = True
                raise
            finally:
                rec["end"] = time.time_ns()
                attempts.append(rec)
                if rec.get("not_sent"):
                    suffix = f"preconnect-{rec['start']}"
                    save(folder / f"{arm}-{k}-{number}.{suffix}.json", rec)
                    intent = folder / f"{arm}-{k}-{number}.intent"
                    intent.rename(intent.with_suffix("." + suffix + ".intent"))
                else:
                    save(folder / f"{arm}-{k}-{number}.call.json", rec)
        adapter = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        output = request_integrated_output(adapter, model, row, read(folder / "tags.json"), kind="product",
                                           system_prompt=prompt)
    labels = read(folder / "leaves.json")
    hits = {labels[str(x["tag_id"])] for x in output["labels"] if x["tag_result"] == "HIT"}
    gold = read(folder / "local-gold.json")[str(k)]["expected"]
    save(result_path, {"status": "valid", "hits": sorted(hits), "exact": hits == {gold}, "output": output,
                       "calls": len(attempts)})
    return int(hits == {gold})


@activity.defn
async def tag_item(spec: dict) -> int:
    run, arm, k = spec["run"], spec["arm"], spec["case"]
    info = activity.info()
    if arm not in ("A", "B") or info.workflow_id != arm_session(run, arm):
        raise ValueError("Session does not own this experiment arm")
    async with MODEL_SLOTS:
        return await asyncio.to_thread(tag, experiment(run), arm, k, info)


def submit_arm(run, arm, recovery_id=None):
    session = arm_session(run, arm)
    if recovery_id:
        folder = experiment(run)
        cases = read(folder / "manifest.json")["items"]
        if all((folder / f"{arm}-{item['case']}.json").is_file() for item in cases):
            return session
    api("/sessions", {"agent_workflow_type": WORKFLOW, "session_id": session})
    receipt = api("/messages", {"session_id": session, "request_id": uid(run, arm, recovery_id or "tag"),
                                "message": {"type": "ask", "payload": {"text": f"执行 {run} {arm}"}}})
    with urlopen(API + "/attach?" + urlencode({"session_id": session}), timeout=360) as stream:
        for line in stream:
            if not line.startswith(b"data:"):
                continue
            event = json.loads(line[5:])
            if event.get("message_id") != receipt["message_id"]:
                continue
            if event["type"] == "message_handler_end":
                api("/sessions/" + session + "/close", {})
                return session
            if event["type"] == "message_handler_error":
                break
    raise RuntimeError("VOC arm did not finish in " + session)


@activity.defn
async def evaluate_registered_case(spec: dict) -> str:
    from skill_eval_voc import execute_item
    info = activity.info()
    async with MODEL_SLOTS:
        return await asyncio.to_thread(execute_item, info.workflow_id, spec["input"], spec["message"], info, WORKER_HASHES)


@activity.defn
async def run_arm(spec: dict) -> str:
    return await asyncio.to_thread(submit_arm, spec["run"], spec["arm"], spec.get("recovery_id"))


@activity.defn
async def case_numbers(run: str) -> list[int]:
    return [i["case"] for i in read(experiment(run) / "manifest.json")["items"]]


@activity.defn
async def finish(run: str) -> str:
    from voc_experiment_export import publish
    folder = experiment(run)
    if not (folder / "comparison.json").is_file():
        await asyncio.to_thread(publish, folder)
    await asyncio.to_thread(register)
    return summary()


def step(fn, arg, minutes=10):
    retries = RetryPolicy(maximum_attempts=3) if fn is finish else ONCE
    return workflow.execute_activity(fn, arg, start_to_close_timeout=timedelta(minutes=minutes), retry_policy=retries)


@agent.defn(name=WORKFLOW)
class ProductAgent:
    @agent.init
    def __init__(self, config: AgentConfig) -> None:
        self._runner = AgentWorkflowRunner(config, stream=WorkflowStream(),
                                           approval_policy_default=ToolApprovalPolicy.allow_inherently_safe())

    @agent.accepts
    async def ask(self, message: TextMessage) -> TextReply:
        """发送 AB 1 2 运行指定版本，或发送「比较」查看跨会话命中率。"""
        if workflow.info().workflow_id.startswith("eval-"):
            payload = {"input": message.text, "message": self._runner.current_stream_context.message_id}
            return TextReply(text=await step(evaluate_registered_case, payload))
        parts = message.text.split()
        if len(parts) == 2 and parts[0] in ("同步", "恢复"):
            try:
                run = str(uuid.UUID(parts[1]))
            except ValueError:
                return TextReply(text="请输入实验 UUID。")
            if parts[0] == "恢复":
                recovery_id = str(workflow.uuid4())
                await asyncio.gather(*(step(run_arm, {"run": run, "arm": arm, "recovery_id": recovery_id}) for arm in "AB"))
            return TextReply(text=await step(finish, run))
        if len(parts) == 3 and parts[0] == "执行" and parts[2] in ("A", "B"):
            run, arm = parts[1:]
            if workflow.info().workflow_id == arm_session(run, arm):
                cases = await step(case_numbers, run)
                scores = await asyncio.gather(*(step(tag_item, {"run": run, "arm": arm, "case": k}) for k in cases))
                return TextReply(text=f"{SKILL} · {arm} · 命中 {sum(scores)}/{len(cases)}（{sum(scores)/len(cases):.1%}）")
        if len(parts) == 3 and parts[0].upper() == "AB" and all(p.isascii() and p.isdigit() and int(p)>0 for p in parts[1:]):
            run = str(workflow.uuid4())
            await step(prepare, {"run": run, "versions": list(map(int, parts[1:]))})
            try:
                await asyncio.gather(*(step(run_arm, {"run": run, "arm": arm}) for arm in "AB"))
                return TextReply(text=await step(finish, run))
            except ActivityError:
                return TextReply(text=f"实验 {run} 未完成。发送「恢复 {run}」从已落盘样本继续。")
        return TextReply(text=await workflow.execute_activity(
            compare_history, start_to_close_timeout=timedelta(seconds=30)))


async def main():
    global WORKER_HASHES
    from skill_eval_voc import voc_fingerprints
    WORKER_HASHES = voc_fingerprints()
    os.umask(0o077)
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    client = await Client.connect("localhost:7233", plugins=[AgentKitPlugin()])
    async with Worker(client, task_queue=AGENT, workflows=[ProductAgent], workflow_runner=UnsandboxedWorkflowRunner(),
                      activities=[compare_history, prepare, run_arm, case_numbers, tag_item, evaluate_registered_case, finish]):
        register()
        await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
