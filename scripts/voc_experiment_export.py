"""Publish only identity, timings, token counts and exact-match scores from completed inference."""

import time
from datetime import datetime, timedelta, timezone

from voc_langfuse import AGENT, METRIC, SKILL, cloud, digest, fetch, post, read, save, uid


def span(name, trace, identity, attrs, start, end, parent=None):
    fields = []
    for key, value in attrs.items():
        typed = {"intValue": str(value)} if isinstance(value, int) else {"stringValue": str(value)}
        fields.append({"key": key, "value": typed})
    result = {"name": name, "traceId": trace, "spanId": identity, "kind": 1, "attributes": fields,
              "startTimeUnixNano": str(start), "endTimeUnixNano": str(end), "status": {"code": 1}}
    if parent:
        result["parentSpanId"] = parent
    return result


def publish_arm(client, folder, manifest, arm):
    run = folder.name
    version = manifest["versions"][arm]["number"]
    run_id = uid(AGENT, run, arm, "experiment")
    session = "agent-session-" + uid(AGENT, run, arm)
    run_name = f"VOC {run[:8]} · {arm} · v{version}"
    spans, expected, scores = [], {}, []
    for item in manifest["items"]:
        k = item["case"]
        result = read(folder / f"{arm}-{k}.json")
        calls = [read(folder / f"{arm}-{k}-{i}.call.json") for i in range(1, result["calls"] + 1)]
        if any(call["session"] != session or not call.get("provider_id") for call in calls):
            raise ValueError("Missing successful provider response for this session")
        trace = digest(run_id + item["id"])[:32]
        root = digest(trace + "item")[:16]
        value = int(result["exact"])
        score_id = uid(trace, METRIC)
        expected[item["id"]] = (trace, score_id, value)
        attrs = {"langfuse.experiment.id": run_id, "langfuse.experiment.name": run_name,
                 "langfuse.experiment.dataset.id": manifest["dataset"], "langfuse.experiment.item.id": item["id"],
                 "langfuse.experiment.item.root_observation_id": root, "session.id": session,
                 "langfuse.experiment.metadata.skill": SKILL, "langfuse.experiment.metadata.agent": AGENT,
                 "langfuse.experiment.metadata.prompt_version": str(version)}
        if item.get("version"):
            attrs["langfuse.experiment.item.version"] = item["version"]
        spans.append(span("voc.tag.item", trace, root, attrs, calls[0]["start"], calls[-1]["end"]))
        for i, call in enumerate(calls):
            fields = {**attrs, "langfuse.observation.type": "generation", "langfuse.observation.model.name": call["model"],
                      "langfuse.observation.prompt.name": manifest["prompt"], "langfuse.observation.prompt.version": version}
            for key, attr in [("prompt_tokens", "input"), ("completion_tokens", "output")]:
                if key in call["usage"]:
                    fields[f"gen_ai.usage.{attr}_tokens"] = call["usage"][key]
            spans.append(span("voc.tag.model", trace, digest(trace + str(i))[:16], fields,
                              call["start"], call["end"], parent=root))
        scores.append({"id": score_id, "traceId": trace, "observationId": root, "name": METRIC,
                       "value": value, "dataType": "NUMERIC"})
    response = post(client, "otel/v1/traces", {"resourceSpans": [{
        "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": AGENT}}]},
        "scopeSpans": [{"scope": {"name": SKILL}, "spans": spans}]}]},
        headers={"x-langfuse-ingestion-version": "4"})
    if int(response.get("partialSuccess", {}).get("rejectedSpans", 0)):
        raise ValueError("Langfuse rejected experiment spans")
    for score in scores:
        post(client, "scores", score)

    start_ns = min(int(s["startTimeUnixNano"]) for s in spans)
    since = (datetime.fromtimestamp(start_ns/1e9, timezone.utc) - timedelta(minutes=1)).isoformat()
    for _ in range(40):
        experiments = fetch(client, "experiments", id=run_id, fromStartTime=since)["data"]
        rows = fetch(client, "experiment-items", experimentId=run_id, fields="core,dataset,scores",
                     fromStartTime=since)["data"]
        verified = {r["experimentItemId"]: (r["traceId"], s["id"], s["value"]) for r in rows
                    if r["experimentId"] == run_id and r.get("experimentDatasetId") == manifest["dataset"]
                    for s in r.get("scores") or [] if s["name"] == METRIC}
        if (verified == expected and len(rows) == len(expected) and len(experiments) == 1
                and experiments[0]["datasetId"] == manifest["dataset"] and experiments[0]["itemCount"] == len(rows)):
            break
        time.sleep(2)
    else:
        raise RuntimeError("Cloud experiment membership or scores have not reconciled; repeat export only")
    return {"session": session, "version": version, "prompt_sha256": manifest["versions"][arm]["sha256"],
            "experiment": run_id, "hits": sum(s["value"] for s in scores), "total": len(scores),
            "calls": len(spans) - len(scores), "items": expected}


def publish(folder):
    manifest = read(folder / "manifest.json")
    report = {"run": folder.name, "agent": AGENT, "skill": SKILL, "prompt": manifest["prompt"],
              "dataset": manifest["dataset"], "arms": {}}
    with cloud() as client:
        for arm in "AB":
            report["arms"][arm] = publish_arm(client, folder, manifest, arm)
    save(folder / "comparison.json", report)
    return report
