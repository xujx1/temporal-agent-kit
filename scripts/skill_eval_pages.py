"""HTTP integration guide and Langfuse evidence for current and historical experiments."""

import html
import json
import os
import shlex
import uuid
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlencode

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse

from personal_hub_e2e import api
from skill_eval_bindings import list_bindings
from skill_eval_runs import cloud_scores, observation_instruction, runs_root, session_state
from voc_langfuse import ROOT as VOC_ROOT, METRIC as VOC_METRIC, cloud, fetch, read

router = APIRouter(tags=["Integration and observability"])
esc = html.escape


def page(title, body):
    return HTMLResponse(f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}</title><style>
:root{{color-scheme:light dark}}body{{font:16px/1.65 system-ui,sans-serif;max-width:1080px;margin:auto;padding:2rem}}
h1,h2{{line-height:1.3}}h2{{margin-top:2rem}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:#8882;padding:1rem}}
th,td{{text-align:left;border-bottom:1px solid #8885;padding:.45rem .8rem}}table{{border-collapse:collapse}}a{{color:light-dark(#164b9b,#a2baff)}}
</style><a href="/">业务 Agent 控制台</a><h1>{esc(title)}</h1>{body}</html>""")


def anchor(url, label):
    return f'<a href="{esc(url, quote=True)}">{esc(str(label))}</a>'


def curl(path, payload=None):
    command = "curl -sS " + shlex.quote("http://127.0.0.1:8000" + path)
    if payload is not None:
        command += " -H 'Content-Type: application/json' --data " + shlex.quote(
            json.dumps(payload, ensure_ascii=False)
        )
    return "<pre><code>" + esc(command) + "</code></pre>"


@router.get("/evaluation-guide", response_class=HTMLResponse)
def guide(agent: str | None = None, session: str | None = None):
    agents = api("/agents")["agents"]
    session_id = session or "替换为创建结果中的 workflow_id"
    if session:
        info = session_state(session)
        if info is None:
            raise HTTPException(404, "Session 不存在")
        agent = next((a["key"] for a in agents if a["workflow_type"] == info["agent_workflow_type"]), agent)
    descriptor = next((a for a in agents if a["key"] == agent), None)
    if agent and descriptor is None:
        raise HTTPException(404, "Agent 不存在")
    key = agent or "review-reply-v1"
    workflow = descriptor["workflow_type"] if descriptor else "ReviewReplyV1"
    registration_path = "/agents/" + quote(key, safe="") + "/registration"
    schema = (api(registration_path).get("schema") or {}) if descriptor else {}
    handlers = schema.get("handlers", {})
    handler = "ask" if "ask" in handlers else next(iter(handlers), "ask")
    session_payload = {"agent_workflow_type": workflow}
    if schema.get("init_data"):
        session_payload["data"] = {}
    bindings = list_bindings(key)["bindings"]
    binding = bindings[0] if bindings else {
        "skill": "本地适配器名称", "instruction_source": "skill", "prompt": "托管 Skill 名称", "dataset": "数据集名称"
    }
    session_query = urlencode({"session_id": session_id})
    body = (
        "<p>"
        + esc(key + " · " + workflow)
        + "</p><h2>注册 Agent</h2><p>服务端注册工作流类型、任务队列与接口描述，Worker 运行对应代码。可从当前注册记录取得完整请求体。</p>"
    )
    body += curl("/api" + registration_path)
    body += "<pre>curl -sS http://127.0.0.1:8000/api/agents -H 'Content-Type: application/json' --data-binary @agents.json</pre><p>agents.json 使用 {&quot;agents&quot;:[注册记录]} 格式。</p>"
    body += "<h2>创建会话并触发业务任务</h2>" + curl("/api/sessions", session_payload)
    if session_payload.get("data") is not None:
        body += "<p>按注册记录的 init_data 填写 data 中的启动参数。</p>"
    if handlers:
        body += (
            "<details><summary>当前 Agent 的消息类型和字段</summary><pre>"
            + esc(
                json.dumps(
                    {"handlers": handlers, "$defs": schema.get("$defs", {})}, indent=2, ensure_ascii=False
                )
            )
            + "</pre></details>"
        )
    body += (
        "<p>用响应中的 workflow_id 填入 session_id。每个新任务使用新的 request_id，重试同一任务复用原值。</p>"
    )
    body += curl(
        "/api/messages",
        {
            "session_id": session_id,
            "request_id": str(uuid.uuid4()),
            "message": {"type": handler, "payload": {"text": "替换为业务输入"} if handler == "ask" else {}},
        },
    )
    body += (
        "<p>按返回的 message_id 过滤事件，message_handler_end 含最终输出；message_handler_error 表示业务执行失败。</p>"
        + curl("/api/attach?" + session_query)
    )
    body += curl("/api/sessions/" + quote(session_id, safe=""))
    body += "<h2>数据集与评测任务</h2>" + curl("/api/evaluations/catalog")
    body += curl("/api/evaluations/managed-skills")
    body += curl(
        "/api/evaluations/datasets",
        {"name": "example-reviews", "items": [{"input": "合成样本：包装破损", "expected": "damaged"}]},
    )
    body += curl(
        "/api/evaluations/bindings/" + quote(key, safe=""),
        {
            **binding,
            "prompt": binding.get("prompt", "已存在的 Prompt 名称"),
            "scorer": binding.get("scorer", "policy_reply"),
        },
    )
    body += "<p>启动时服务返回 HTTP 202 和实验 id。同一启动请求重试可复用 UUID 格式的 request_id。</p>"
    body += curl(
        "/api/evaluations/runs",
        {
            "agent": key,
            "skill": binding["skill"],
            "dataset": binding["dataset"],
            "prompt": binding["prompt"],
            "instruction_source": binding.get("instruction_source", "prompt"),
            "versions": [1, 2],
            "request_id": str(uuid.uuid4()),
        },
    )
    body += "<p>用实验 id 查询状态、按样本回读评分及 Trace。中断后调用 resume，已落盘结果继续复用。</p>"
    body += (
        curl("/api/evaluations/runs/<id>")
        + curl("/api/evaluations/runs/<id>/observability")
        + curl("/api/evaluations/runs/<id>/resume", {})
    )
    body += anchor("/docs", "打开可执行的 OpenAPI 文档")
    body += "<h2>为新 Agent 接入评测</h2><p>当前执行器通过 ask 接收含 text 的消息，读取回复中的 text。注册 schema 可用 x-evaluation-adapters 声明 skill、skill_sha256 和 tool_sha256。Worker 按会话加载实验清单，使用锁定版本的托管 Skill 或 Prompt 和指定模型，并写入该实验臂的版本回执。评价回复与 VOC 商品打标均提供实现示例。</p>"
    return page("HTTP 接入文档", body)


def local_evidence(run):
    folder = runs_root() / run
    if (folder / "manifest.json").exists():
        m = read(folder / "manifest.json")
        arms = []
        for arm in m["arms"]:
            f = folder / f"verified-{arm['arm']}.json"
            if f.exists():
                arms.append(read(f))
        return m["agent"], m["skill"], m["dataset_id"], m["scorer"], arms
    old = VOC_ROOT / run
    if not (old / "comparison.json").exists():
        raise HTTPException(404, "实验尚无可查询的评测记录")
    r = read(old / "comparison.json")
    arms = []
    for a, data in r["arms"].items():
        start = min(read(p)["start"] for p in old.glob(f"{a}-*.call.json"))
        since = (datetime.fromtimestamp(start / 1e9, timezone.utc) - timedelta(minutes=1)).isoformat()
        arms.append({**data, "arm": a, "since": since})
    return r["agent"], r["skill"], r["dataset"], VOC_METRIC, arms


@router.get("/api/evaluations/runs/{run_id}/observability")
def evidence(run_id: uuid.UUID):
    agent, skill, dataset, scorer, arms = local_evidence(str(run_id))
    out = {
        "agent": agent,
        "skill": skill,
        "dataset": dataset,
        "scorer": scorer,
        "arms": [],
        "project_url": None,
    }
    try:
        connection = cloud()
    except KeyError:
        connection = nullcontext(None)
    with connection as c:
        try:
            projects = fetch(c, "projects")["data"] if c is not None else []
            if len(projects) == 1:
                out["project_url"] = (
                    os.environ["LANGFUSE_BASE_URL"].rstrip("/")
                    + "/project/"
                    + quote(projects[0]["id"], safe="")
                )
        except httpx.HTTPError:
            pass
        for arm in arms:
            source = "local_snapshot"
            checked = arm.get("verified_at")
            scores = arm["items"]
            try:
                if c is not None:
                    scores = cloud_scores(c, arm["experiment"], dataset, arm["since"], scorer)
                    source = "langfuse"
                    checked = datetime.now(timezone.utc).isoformat()
            except httpx.HTTPError:
                pass
            out["arms"].append(
                {
                    "arm": arm["arm"],
                    "version": arm["version"],
                    "instruction_source": arm.get("instruction_source", "prompt"),
                    "instruction_name": arm.get("instruction_name"),
                    "session": arm["session"],
                    "experiment": arm["experiment"],
                    "experiment_url": (
                        out["project_url"]
                        + "/experiments/results?"
                        + urlencode({"baseline": arm["experiment"]})
                        if out["project_url"]
                        else None
                    ),
                    "source": source,
                    "checked_at": checked,
                    "matches": scores == arm["items"] if source == "langfuse" else None,
                    "hits": sum(s[2] for s in scores.values()),
                    "scored": len(scores),
                    "total": len(arm["items"]),
                    "items": [dict(item=i, trace=s[0], score_id=s[1], score=s[2]) for i, s in scores.items()],
                }
            )
    return out


@router.get("/evaluation-observability/{run_id}", response_class=HTMLResponse)
def observation_page(run_id: uuid.UUID):
    r = evidence(run_id)
    body = (
        "<p>"
        + esc(r["skill"] + " · " + r["scorer"])
        + "</p><p>评分器在本机计算得分。打开此页时会重新核对实验中每条样本的分数。</p>"
    )
    if not r["arms"]:
        body += "<p>实验正在进行，尚无已核对的 Dataset Run。</p>"
    for arm in r["arms"]:
        state = (
            "云端回读一致"
            if arm["matches"]
            else ("云端回读有差异" if arm["source"] == "langfuse" else "云端暂不可用，显示本机快照")
        )
        kind = "托管 Skill" if arm["instruction_source"] == "skill" else "Prompt"
        body += f"<h2>{esc(arm['arm'])} · {kind} v{int(arm['version'])}</h2><p>{esc(state)} · 得分 {arm['hits']:g}/{arm['total']} · 已读分数 {arm['scored']} 条</p>"
        body += (
            "<p>核对时间 "
            + esc(arm["checked_at"] or "旧记录未保存时间")
            + " · "
            + anchor("/?" + urlencode({"s": arm["session"]}), "打开执行 Session")
            + "</p>"
        )
        body += (
            "<p>实验记录 "
            + esc(arm["experiment"])
            + "</p><table><thead><tr><th>匿名样本</th><th>得分</th><th>Trace</th><th>Score ID</th></tr></thead><tbody>"
        )
        for row in arm["items"]:
            trace = row["trace"]
            link = anchor(f"/evaluation-observability/{run_id}/traces/" + quote(trace, safe=""), trace)
            body += f"<tr><td>{esc(row['item'])}</td><td>{row['score']:g}</td><td>{link}</td><td>{esc(row['score_id'])}</td></tr>"
        body += "</tbody></table>"
    return page("评分与 Trace", body)


@router.get("/evaluation-observability/{run_id}/traces/{trace_id}", response_class=HTMLResponse)
def trace_page(run_id: uuid.UUID, trace_id: str):
    _, _, _, _, arms = local_evidence(str(run_id))
    arm = next((a for a in arms if any(row[0] == trace_id for row in a["items"].values())), None)
    if arm is None:
        raise HTTPException(404, "实验中没有这条调用记录")
    body = anchor(f"/evaluation-observability/{run_id}", "返回实验评分")
    body += (
        "<p>"
        + esc(trace_id)
        + " · "
        + anchor("/?" + urlencode({"s": arm["session"]}), "打开执行会话")
        + "</p>"
    )
    observations = []
    try:
        with cloud() as client:
            params = {"traceId": trace_id, "fields": "core,basic,model,prompt,metadata", "limit": 100}
            while True:
                result = fetch(client, "v2/observations", **params)
                observations.extend(o for o in result["data"] if o["traceId"] == trace_id)
                cursor = result.get("meta", {}).get("cursor")
                if not cursor:
                    break
                params["cursor"] = cursor
    except (httpx.HTTPError, KeyError):
        return page("调用明细", body + "<p>当前无法读取调用明细，请稍后刷新。</p>")
    if not observations:
        return page("调用明细", body + "<p>尚未读取到这条 Trace 的调用记录。</p>")
    body += "<table><thead><tr><th>调用</th><th>开始时间</th><th>结束时间</th><th>模型</th><th>指令版本</th></tr></thead><tbody>"
    for row in sorted(observations, key=lambda o: o["startTime"]):
        name, version = observation_instruction(row, arm.get("instruction_source") == "skill")
        prompt = f"{name} v{version}" if name and version is not None else "—"
        values = (row["name"], row["startTime"], row.get("endTime"), row.get("model"), prompt)
        body += "<tr>" + "".join("<td>" + esc(str(v or "—")) + "</td>" for v in values) + "</tr>"
    return page("调用明细", body + "</tbody></table>")


@router.get("/api/evaluations/skills/{agent}")
def skill_projection(agent: str):
    from skill_eval_runs import list_runs

    registration = api("/agents/" + quote(agent, safe="") + "/registration")
    specs = (registration.get("schema") or {}).get("x-skills", [])
    groups = {(s["name"], s["prompt"], s["dataset"], s.get("instruction_source", "prompt")): s for s in specs}

    def group_for(row):
        key = (row["skill"], row["prompt"], row["dataset"], row.get("instruction_source", "prompt"))
        return groups.setdefault(
            key, dict(name=key[0], prompt=key[1], dataset=key[2], instruction_source=key[3], experiments=[])
        )

    for binding in list_bindings(agent)["bindings"]:
        group_for(binding)
    for r in reversed(list_runs(agent)["runs"]):
        if r["status"] != "completed":
            continue
        s = group_for(r)
        s["experiments"].insert(0, {"id": r["id"], "dataset_id": r["dataset_id"], "sessions": r["arms"]})
    return {"skills": list(groups.values())}
