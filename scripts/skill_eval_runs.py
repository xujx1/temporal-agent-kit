"""Local experiment coordinator. Both arms use the registered agent's ordinary HTTP message handler."""

import fcntl
import inspect
import json
import os
import time
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import urlopen

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, PositiveInt

from personal_hub_e2e import API, api
from skill_eval_bindings import get_binding, load_cases, load_managed_skill
from voc_experiment_export import span
from voc_langfuse import cloud, digest, fetch, post, read, save, uid

router = APIRouter(prefix="/api/evaluations", tags=["Skill evaluations"])
pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="skill-evaluation")
pending = set()
pending_lock = threading.Lock()


def schedule(folder):
    with pending_lock:
        if folder in pending:
            return
        pending.add(folder)

    def work():
        try:
            execute(folder)
        finally:
            with pending_lock:
                pending.discard(folder)

    try:
        pool.submit(work)
    except RuntimeError:
        with pending_lock:
            pending.discard(folder)
        raise


def runs_root():
    return (
        Path(os.environ.get("PERSONAL_HUB_DATA", "~/.personal-agent-hub")).expanduser()
        / "evaluation-studio"
        / "runs"
    )


class RunRequest(BaseModel):
    agent: str = Field(min_length=1)
    skill: str = Field(min_length=1)
    dataset: str = Field(min_length=1)
    versions: list[PositiveInt] = Field(min_length=2, max_length=2)
    prompt: str | None = None
    instruction_source: str | None = None
    request_id: uuid.UUID | None = None


def checksum(value):
    return digest(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def grade(scorer, expected, output, events):
    if scorer == "policy_reply":
        starts = {
            e["tool_id"]: e["tool_input"].get("topic")
            for e in events
            if e["type"] == "tool_start"
            and e.get("tool_name") == "lookup_policy"
            and isinstance(e.get("tool_input"), dict)
        }
        topics = [
            starts[e["tool_id"]]
            for e in events
            if e["type"] == "tool_end"
            and e.get("tool_id") in starts
            and e.get("tool_name") == "lookup_policy"
            and e.get("tool_output")
        ]
        return int(bool(output.strip()) and set(topics) == {expected.strip()})
    if scorer == "label_exact":
        return int(set(json.loads(output)["hits"]) == {s.strip() for s in expected.split("；") if s.strip()})
    if scorer == "text_exact":
        return int(output.strip() == expected.strip())
    raise ValueError("未注册此评分器")


def get_local(binding, agent):
    from skill_eval_voc import builtin_voc, voc_cases

    if builtin_voc(agent, binding):
        return voc_cases()
    return load_cases(binding["dataset"])


def fingerprints(registration, skill):
    key = registration["key"]
    if (key, skill) == ("review-reply-v1", "review-reply"):
        from examples.personal_hub.evaluation import review_fingerprints

        return review_fingerprints()
    if (key, skill) == ("voc-product-evaluation", "voc-product-tagging"):
        from skill_eval_voc import voc_fingerprints

        return voc_fingerprints()
    for spec in (registration.get("schema") or {}).get("x-evaluation-adapters", []):
        if spec.get("skill") == skill and all(
            isinstance(spec.get(k), str) and len(spec[k]) == 64 for k in ("skill_sha256", "tool_sha256")
        ):
            return {k: spec[k] for k in ("skill_sha256", "tool_sha256")}
    raise ValueError("该 Agent 尚未声明可执行的版本锁定适配器，请查看接入文档。")


def pin_instructions(client, binding, version):
    name = binding["prompt"]
    if binding.get("instruction_source") == "skill":
        skill = load_managed_skill(client, name, version)
        if [f["path"] for f in skill["files"]] != ["SKILL.md"]:
            raise ValueError("当前执行器加载根 SKILL.md。此版本包含附属文件，需要支持这些文件的执行器。")
        return {
            "version": version,
            "text": skill["text"],
            "sha256": digest(skill["text"]),
            "files": [{"path": f["path"], "sha256Hash": f["sha256Hash"]} for f in skill["files"]],
        }
    p = fetch(client, "v2/prompts/" + quote(name, safe=""), version=version)
    if p["type"] != "text" or p["version"] != version:
        raise ValueError("本版本支持文本 Prompt，请检查版本号")
    return {"version": version, "text": p["prompt"], "sha256": digest(p["prompt"])}


def prepare(folder, request, binding):
    registration = api("/agents/" + quote(request.agent, safe="") + "/registration")
    pins = fingerprints(registration, request.skill)
    local = get_local(binding, request.agent)
    if not local:
        raise ValueError("数据集没有可在本机解析的样本")
    lookup = {row["ref"]: row for row in local}
    prompts, items = [], []
    with cloud() as client:
        ds = fetch(client, "v2/datasets/" + quote(binding["dataset"], safe=""))
        as_of = datetime.now(timezone.utc).isoformat()
        page = 1
        while True:
            result = fetch(
                client, "dataset-items", datasetName=ds["name"], version=as_of, page=page, limit=100
            )
            for item in result["data"]:
                if item["status"] != "ACTIVE":
                    continue
                ref = (item["input"] or {}).get("ref")
                if (
                    ref not in lookup
                    or item["datasetId"] != ds["id"]
                    or lookup[ref]["id"] != item["id"]
                    or item["input"] != {"ref": ref}
                    or item.get("expectedOutput") is not None
                ):
                    raise ValueError("云端数据集与本机样本引用不一致")
                case = lookup[ref]
                items.append(
                    dict(
                        ref=ref,
                        id=item["id"],
                        input=case["input"],
                        expected=case["expected"],
                        version=item.get("version") or item.get("validFrom") or item.get("updatedAt"),
                    )
                )
            if page >= result["meta"]["totalPages"]:
                break
            page += 1
        if len(items) != len(local) or {i["ref"] for i in items} != set(lookup):
            raise ValueError("样本数量或引用已变化，无法锁版")
        for version in request.versions:
            prompts.append(pin_instructions(client, binding, version))
    arms = [
        {
            "arm": arm,
            "session": f"eval-{folder.name}-{arm}",
            "version": v,
            "experiment": uid("evaluation", folder.name, arm),
            "experiment_name": f"{request.skill} {folder.name[:8]} {arm} v{v}",
        }
        for arm, v in zip("AB", request.versions, strict=True)
    ]
    manifest = {
        **binding,
        **pins,
        "agent": request.agent,
        "workflow": registration["workflow_type"],
        "model": os.environ["OPENAI_MODEL"],
        "export_generations": "coordinator",
        "dataset_id": ds["id"],
        "dataset_as_of": as_of,
        "items": items,
        "dataset_sha256": checksum(sorted(items, key=lambda i: i["id"])),
        "prompts": prompts,
        "versions": request.versions,
        "score_sha256": digest(inspect.getsource(grade)),
        "arms": arms,
    }
    if request.agent == "voc-product-evaluation":
        from skill_eval_voc import stage_voc

        stage_voc(folder, manifest)
    save(folder / "manifest.json", manifest)
    return manifest


def session_state(session):
    try:
        return api("/sessions/" + quote(session, safe=""))
    except HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def one_message(folder, manifest, arm, item):
    arm_name = arm["arm"]
    prefix = folder / f"{arm_name}-{digest(item['id'])}"
    result_path = prefix.with_suffix(".result")
    if result_path.exists():
        return read(result_path)
    dispatch = prefix.with_suffix(".dispatch")
    if not dispatch.exists():
        receipt = api(
            "/messages",
            {
                "session_id": arm["session"],
                "request_id": uid(folder.name, arm_name, item["id"]),
                "message": {"type": "ask", "payload": {"text": item["input"]}},
            },
        )
        save(dispatch, {"message": receipt["message_id"], "started": time.time_ns()})
    receipt = read(dispatch)
    message = receipt["message"]
    events = []
    with urlopen(API + "/attach?" + urlencode({"session_id": arm["session"]}), timeout=300) as stream:
        for line in stream:
            if not line.startswith(b"data:"):
                continue
            event = json.loads(line[5:])
            if event.get("message_id") != message:
                continue
            events.append(event)
            if event["type"] == "message_handler_error":
                raise ValueError("业务消息执行失败，请查看执行 Session。原请求已保留。")
            if event["type"] == "message_handler_end":
                pin = read(folder / f"pin-{arm_name}.json")
                prompt_hash = manifest["prompts"]["AB".index(arm_name)]["sha256"]
                if pin.get("prompt_sha256") != prompt_hash or any(
                    pin.get(k) != manifest[k] for k in ("model", "skill_sha256", "tool_sha256")
                ):
                    raise ValueError("业务 Worker 未确认对应的锁定版本")
                output = event["output"]["text"]
                result = {
                    "id": item["id"],
                    "message": message,
                    "trace": digest(message)[:32],
                    "score": grade(manifest["scorer"], item["expected"], output, events),
                    "start": int(min(e.get("timestamp", receipt["started"] / 1e9) for e in events) * 1e9),
                    "end": int(event["timestamp"] * 1e9),
                    "output": output,
                }
                save(result_path, result)
                return result
    raise ValueError("会话流结束前未收到该消息的完成事件")


def observation_instruction(observation, managed):
    if managed:
        metadata = observation.get("metadata") or {}
        if not isinstance(metadata, dict):
            return None, None
        return metadata.get("managed_skill"), metadata.get("managed_skill_version")
    return observation.get("promptName"), observation.get("promptVersion")


def export_arm(folder, m, arm, results):
    spans, score_rows, expected, generation_ids = [], [], {}, {}
    managed = m.get("instruction_source") == "skill"
    name, version = m["prompt"], arm["version"]
    instruction_attrs = (
        {
            "langfuse.observation.skills_available": json.dumps([{"name": name, "version": version}]),
            "langfuse.observation.metadata.managed_skill": name,
            "langfuse.observation.metadata.managed_skill_version": str(version),
        }
        if managed
        else {
            "langfuse.observation.prompt.name": name,
            "langfuse.observation.prompt.version": version,
        }
    )
    for item, r in zip(m["items"], results, strict=True):
        trace = r["trace"]
        root = digest(trace + "-item")[:16]
        attrs = {
            "session.id": arm["session"],
            "langfuse.experiment.id": arm["experiment"],
            "langfuse.experiment.name": arm["experiment_name"],
            "langfuse.experiment.dataset.id": m["dataset_id"],
            "langfuse.experiment.item.id": item["id"],
            "langfuse.experiment.item.root_observation_id": root,
            "langfuse.experiment.metadata.skill": m["skill"],
            "langfuse.experiment.metadata.agent": m["agent"],
            "langfuse.experiment.metadata.instruction_source": "skill" if managed else "prompt",
            "langfuse.experiment.metadata.instruction_version": str(version),
        }
        if not managed:
            attrs["langfuse.experiment.metadata.prompt_version"] = str(version)
        if item["version"]:
            attrs["langfuse.experiment.item.version"] = item["version"]
        spans.append(span(m["skill"] + ".item", trace, root, attrs, r["start"], r["end"]))
        records = []
        if m["agent"] == "voc-product-evaluation":
            records = read(folder / ("voc-calls-" + r["message"] + ".json"))
        elif m["agent"] == "review-reply-v1" and m.get("export_generations") == "coordinator":
            from examples.personal_hub.evaluation import read_review_evidence

            proof = read_review_evidence(folder, arm["arm"], r["message"])
            if not proof or any(
                not e.get("provider_id")
                or e["error"]
                or e["trace_id"] != trace
                or e["prompt_sha256"] != m["prompts"]["AB".index(arm["arm"])]["sha256"]
                or any(e[k] != m[k] for k in ("skill_sha256", "tool_sha256", "model"))
                for e in proof
            ):
                raise ValueError("无法核对该消息实际运行的模型和版本")
            records = [
                {
                    "model": e["provider_model"] or e["model"],
                    "start": e["start_ns"],
                    "end": e["end_ns"],
                    "usage": e["usage"],
                    "provider_id": e["provider_id"],
                }
                for e in proof
            ]
        for i, record in enumerate(records):
            fields = {
                **attrs,
                "langfuse.observation.type": "generation",
                "langfuse.observation.model.name": record["model"],
                **instruction_attrs,
            }
            for source, target in (("prompt_tokens", "input"), ("completion_tokens", "output")):
                if source in record.get("usage", {}):
                    fields[f"gen_ai.usage.{target}_tokens"] = record["usage"][source]
            span_id = digest(trace + str(i))[:16]
            generation_ids.setdefault(trace, set()).add(span_id)
            spans.append(
                span(m["skill"] + ".model", trace, span_id, fields, record["start"], record["end"], root)
            )
        score_id = uid(trace, m["scorer"])
        score_rows.append(
            {
                "id": score_id,
                "name": m["scorer"],
                "traceId": trace,
                "observationId": root,
                "value": r["score"],
                "dataType": "NUMERIC",
            }
        )
        expected[item["id"]] = [trace, score_id, r["score"]]
    since = (
        datetime.fromtimestamp(min(r["start"] for r in results) / 1e9, timezone.utc) - timedelta(minutes=2)
    ).isoformat()
    with cloud() as client:
        receipt = post(
            client,
            "otel/v1/traces",
            {
                "resourceSpans": [
                    {
                        "resource": {"attributes": []},
                        "scopeSpans": [{"scope": {"name": m["skill"]}, "spans": spans}],
                    }
                ]
            },
            headers={"x-langfuse-ingestion-version": "4"},
        )
        if int(receipt.get("partialSuccess", {}).get("rejectedSpans", 0)):
            raise ValueError("部分调用记录未能同步")
        for score in score_rows:
            post(client, "scores", score)
        deadline = time.monotonic() + 120
        while True:
            actual = cloud_scores(client, arm["experiment"], m["dataset_id"], since, m["scorer"])
            if actual == expected:
                for trace, ids in generation_ids.items():
                    observed = fetch(
                        client,
                        "v2/observations",
                        traceId=trace,
                        type="GENERATION",
                        fields="core,prompt,metadata,io",
                    )["data"]
                    correct = {
                        o["id"]
                        for o in observed
                        if observation_instruction(o, managed) in ((name, version), (name, str(version)))
                        and not o.get("input")
                        and not o.get("output")
                    }
                    if correct != ids:
                        break
                else:
                    break
            if time.monotonic() > deadline:
                raise ValueError("云端评分尚未对齐，可以恢复同步")
            time.sleep(2)
    return {
        **arm,
        "instruction_source": "skill" if managed else "prompt",
        "instruction_name": name,
        "hits": int(sum(row[2] for row in actual.values())),
        "total": len(actual),
        "generations": sum(map(len, generation_ids.values())),
        "since": since,
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "items": actual,
    }


def cloud_scores(client, experiment, dataset, since, scorer):
    rows = {}
    cursor = None
    while True:
        params = {
            "experimentId": experiment,
            "fromStartTime": since,
            "fields": "core,dataset,scores",
            "limit": 100,
        }
        response = fetch(client, "experiment-items", **params, **({"cursor": cursor} if cursor else {}))
        for item in response["data"]:
            if item["experimentId"] != experiment or item.get("experimentDatasetId") != dataset:
                raise ValueError("云端实验或数据集不匹配")
            scores = [s for s in item.get("scores") or [] if s["name"] == scorer]
            if len(scores) == 1:
                s = scores[0]
                rows[item["experimentItemId"]] = [item["traceId"], s["id"], s["value"]]
        cursor = response["meta"].get("cursor")
        if not cursor:
            return rows


def execute(folder):
    state_file = folder / "status.json"
    with (folder / "lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        state = read(state_file)
        if state["status"] == "completed":
            return
        try:
            state.update(status="preparing", error=None)
            save(state_file, state)
            m = (
                read(folder / "manifest.json")
                if (folder / "manifest.json").exists()
                else prepare(
                    folder,
                    RunRequest(**state),
                    state.get("binding") or get_binding(state["agent"], state["skill"], state["dataset"]),
                )
            )
            snapshot = {
                k: m[k]
                for k in (
                    "model",
                    "skill_sha256",
                    "tool_sha256",
                    "dataset_sha256",
                    "score_sha256",
                    "scorer",
                    "dataset_as_of",
                )
            }
            snapshot["prompt_sha256"] = [p["sha256"] for p in m["prompts"]]
            snapshot["instruction_source"] = m.get("instruction_source", "prompt")
            state.update(
                snapshot=snapshot, arms=m["arms"].copy(), dataset_id=m["dataset_id"], prompt=m["prompt"]
            )
            if m["score_sha256"] != digest(inspect.getsource(grade)):
                raise ValueError("评分器已变更，恢复需要对应代码版本")
            for index, arm in enumerate(m["arms"]):
                checkpoint = folder / f"verified-{arm['arm']}.json"
                if not checkpoint.exists():
                    state["status"] = "running"
                    save(state_file, state)
                    session = arm["session"]
                    if session_state(session) is None:
                        api("/sessions", {"agent_workflow_type": m["workflow"], "session_id": session})
                    results = [one_message(folder, m, arm, item) for item in m["items"]]
                    if not session_state(session)["closed"]:
                        api("/sessions/" + session + "/close", {})
                    state["status"] = "exporting"
                    save(state_file, state)
                    save(checkpoint, export_arm(folder, m, arm, results))
                state["arms"][index] = {k: v for k, v in read(checkpoint).items() if k != "items"}
                save(state_file, state)
            state["status"] = "completed"
        except Exception as exc:
            import logging

            logging.getLogger(__name__).exception("Evaluation %s stopped", folder.name)
            state.update(
                status="failed",
                error=(
                    str(exc)
                    if isinstance(exc, ValueError)
                    else getattr(exc, "detail", None) or f"{type(exc).__name__}：请检查服务日志并恢复"
                ),
            )
        save(state_file, state)


@contextmanager
def creation_lock():
    root = runs_root()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root / ".create-lock").open("a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def run_state(folder):
    state = read(folder / "status.json")
    with pending_lock:
        queued_here = folder in pending
    if state["status"] in ("running", "exporting", "preparing", "queued") and not queued_here:
        with (folder / "lock").open("a+") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                pass
            else:
                state["status"] = "interrupted"
    return state


@router.post("/runs", status_code=202)
def start(request: RunRequest):
    with creation_lock():
        ident = request.request_id or uuid.uuid4()
        folder = runs_root() / str(ident)
        if folder.exists():
            state = run_state(folder)
            if any(state[k] != getattr(request, k) for k in ("agent", "skill", "dataset", "versions")):
                raise HTTPException(409, "request_id 与已有请求冲突")
            check_selected_binding(request, state)
            return state
        binding = get_binding(request.agent, request.skill, request.dataset)
        check_selected_binding(request, binding)
        folder.mkdir(mode=0o700)
        state = {
            **request.model_dump(exclude={"request_id"}),
            "id": str(ident),
            "status": "queued",
            "prompt": binding["prompt"],
            "instruction_source": binding.get("instruction_source", "prompt"),
            "binding": binding,
            "arms": [],
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        save(folder / "status.json", state)
        schedule(folder)
        return state


def check_selected_binding(request, binding):
    if (request.prompt is not None and request.prompt != binding["prompt"]) or (
        request.instruction_source is not None
        and request.instruction_source != binding.get("instruction_source", "prompt")
    ):
        raise HTTPException(409, "此 Agent 的指令绑定已更新，请刷新后重新选择版本")


@router.get("/runs")
def list_runs(agent: str):
    return {
        "runs": sorted(
            [s for p in runs_root().glob("*/status.json") if (s := run_state(p.parent))["agent"] == agent],
            key=lambda s: s["created_at"],
            reverse=True,
        )
    }


@router.get("/runs/{run_id}")
def get_run(run_id: uuid.UUID):
    folder = runs_root() / str(run_id)
    if not (folder / "status.json").is_file():
        raise HTTPException(404, "实验不存在")
    return run_state(folder)


@router.post("/runs/{run_id}/resume", status_code=202)
def resume(run_id: uuid.UUID):
    state = get_run(run_id)
    if state["status"] != "completed":
        schedule(runs_root() / str(run_id))
    return state
