"""Export one OTLP/HTTP generation per provider attempt, correlated by message ID."""

import hashlib
import json
import logging
import os
import secrets

import httpx


def trace_id(message_id: str) -> str:
    return hashlib.sha256(message_id.encode()).hexdigest()[:32]


async def observe_generation(request, response, start_ns, end_ns, info, error, experiment=None):
    public = os.environ.get("LANGFUSE_PUBLIC_KEY")
    secret = os.environ.get("LANGFUSE_SECRET_KEY")
    if not public and not secret:
        return
    try:
        if not public or not secret:
            raise ValueError("incomplete Langfuse key pair")
        url = os.environ.get("LANGFUSE_BASE_URL", "https://jp.cloud.langfuse.com").rstrip("/")
        fields = {
            "langfuse.observation.type": "generation",
            "langfuse.observation.model.name": response.get("model") or request["model"],
            "gen_ai.request.model": request["model"],
            "session.id": info.workflow_id,
            "langfuse.trace.name": "review-reply",
            "langfuse.release": request["release"],
            "temporal.run_id": info.workflow_run_id,
            "temporal.activity_id": info.activity_id,
            "temporal.attempt": info.attempt,
            "message.id": request["message_id"],
        }
        usage = response.get("usage") or {}
        for source, target in (("prompt_tokens", "input"), ("completion_tokens", "output")):
            if isinstance(usage.get(source), int):
                fields[f"gen_ai.usage.{target}_tokens"] = usage[source]
        if experiment:
            fields.update(experiment)
        elif os.environ.get("LANGFUSE_CAPTURE_REVIEW_CONTENT", "").lower() == "true":
            fields["langfuse.observation.input"] = json.dumps(request["messages"], ensure_ascii=False)
            fields["langfuse.observation.output"] = json.dumps(response.get("choices", []), ensure_ascii=False)
        attrs = []
        for key, value in fields.items():
            encoded = {"intValue": str(value)} if isinstance(value, int) else {"stringValue": value}
            attrs.append({"key": key, "value": encoded})
        span = {
            "name": "review-reply.model",
            "traceId": trace_id(request["message_id"]),
            "spanId": secrets.token_hex(8),
            "kind": 3,
            "startTimeUnixNano": str(start_ns),
            "endTimeUnixNano": str(end_ns),
            "attributes": attrs,
            "status": {"code": 2, "message": error} if error else {"code": 1},
        }
        if experiment and (root := experiment.get("langfuse.experiment.item.root_observation_id")):
            span["parentSpanId"] = root
        scopes = [{"scope": {"name": "personal-agent-hub"}, "spans": [span]}]
        resource = {"attributes": [{"key": "service.name", "value": {"stringValue": "personal-agent-hub"}}]}
        async with httpx.AsyncClient(timeout=5, auth=(public, secret)) as client:
            sent = await client.post(
                url + "/api/public/otel/v1/traces",
                headers={"x-langfuse-ingestion-version": "4"},
                json={"resourceSpans": [{"resource": resource, "scopeSpans": scopes}]},
            )
            sent.raise_for_status()
            if sent.content and int(sent.json().get("partialSuccess", {}).get("rejectedSpans", 0)):
                raise ValueError("Langfuse rejected generation")
    except Exception as exc:
        # An observability failure must never cause a paid model call to be retried.
        logging.getLogger(__name__).warning("Langfuse export failed (%s)", type(exc).__name__)
