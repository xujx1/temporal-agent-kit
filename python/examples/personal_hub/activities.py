"""Worker-side Skill loading, model inference and local document activities."""

import hashlib
import os
import stat
import tempfile
import time
import tomllib
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field
from temporalio import activity
from temporalio.exceptions import ApplicationError

from examples.personal_hub import evaluation
from examples.personal_hub.observability import observe_generation, trace_id
from examples.personal_hub.review_policy import PolicyQuery, lookup_policy


# Snapshot the code loaded by this worker. A running worker cannot attest to later edits on disk.
_WORKER_FINGERPRINTS = evaluation.review_fingerprints()


def _evaluation_pin():
    session = activity.info().workflow_id if activity.in_activity() else None
    try:
        return evaluation.load_review_pin(data_root(), session, _WORKER_FINGERPRINTS)
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, OSError) as exc:
        raise ApplicationError(f"Invalid evaluation pin: {exc}", non_retryable=True) from exc


class Skill(BaseModel):
    model_config = ConfigDict(extra="forbid")
    release: Literal["review-reply-v1"]
    model_profile: Literal["review"]
    tools: list[Literal["lookup_policy"]] = Field(min_length=1, max_length=1)
    max_model_calls: int = Field(ge=2, le=8)
    max_tool_calls: int = Field(ge=1, le=8)
    instructions: str = Field(min_length=1)
    model: str = Field(min_length=1)


@activity.defn
async def load_review_skill() -> Skill:
    folder = Path(__file__).with_name("review_reply")
    manifest = tomllib.loads((folder / "manifest.toml").read_text(encoding="utf-8"))
    pin = _evaluation_pin()
    instructions = (folder / "SKILL.md").read_text(encoding="utf-8")
    model = os.environ.get("OPENAI_MODEL")
    if pin:
        instructions = pin.instructions
        model = pin.receipt["model"]
    if not model or not all(os.environ.get(k) for k in ("OPENAI_API_KEY", "OPENAI_BASE_URL")):
        raise ApplicationError("Configure OPENAI_MODEL, OPENAI_API_KEY and OPENAI_BASE_URL", non_retryable=True)
    return Skill(**manifest, instructions=instructions, model=model)


@activity.defn
async def model_turn(request: dict) -> dict:
    base = os.environ["OPENAI_BASE_URL"].rstrip("/")
    tool = {
        "type": "function",
        "function": {
            "name": "lookup_policy",
            "description": "Look up the approved reply policy for a review category.",
            "parameters": PolicyQuery.model_json_schema(),
        },
    }
    payload = {
        "model": request["model"],
        "messages": request["messages"],
        "tools": [tool],
        "tool_choice": request["tool_choice"],
    }
    info = activity.info()
    pin = _evaluation_pin()
    experiment = None
    if pin:
        if request["model"] != pin.receipt["model"] or request["messages"][0] != {"role": "system", "content": pin.instructions}:
            raise ApplicationError("Model request differs from the evaluation pin", non_retryable=True)
        items = [item for item in pin.manifest["items"] if item["input"] == request["messages"][1]["content"]]
        experiment = {
            "langfuse.observation.prompt.name": pin.receipt["prompt"],
            "langfuse.observation.prompt.version": pin.receipt["version"],
        }
        if len(items) == 1:
            item = items[0]
            root_id = hashlib.sha256((trace_id(request["message_id"]) + "-item").encode()).hexdigest()[:16]
            experiment.update({
                "langfuse.experiment.id": pin.arm["experiment"],
                "langfuse.experiment.name": pin.arm["experiment_name"],
                "langfuse.experiment.dataset.id": pin.manifest["dataset_id"],
                "langfuse.experiment.item.id": item["id"],
                "langfuse.experiment.item.root_observation_id": root_id,
            })
            if item.get("version"):
                experiment["langfuse.experiment.item.version"] = item["version"]
    started = time.time_ns()
    result = {}
    error = None
    try:
        # HTTPX retries connection setup only, before any completion request has been sent.
        transport = httpx.AsyncHTTPTransport(retries=2) if pin else None
        async with httpx.AsyncClient(timeout=60, transport=transport) as client:
            response = await client.post(
                base + "/chat/completions",
                json=payload,
                headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]},
            )
            response.raise_for_status()
            result = response.json()
            choice = result["choices"][0]
            if choice.get("finish_reason") not in ("stop", "tool_calls"):
                raise ValueError("Incomplete model response")
            message = choice["message"]
            reply = {"role": "assistant", "content": message.get("content")}
            if message.get("tool_calls"):
                reply["tool_calls"] = message["tool_calls"]
            return reply
    except Exception as exc:
        error = type(exc).__name__
        raise
    finally:
        ended = time.time_ns()
        if pin:
            evidence = evaluation.evidence_folder(pin.folder, pin.receipt["arm"], request["message_id"])
            usage = result.get("usage") or {}
            evaluation.save_evidence(evidence / f"{info.activity_id}.json", {
                **pin.receipt, "message_id": request["message_id"], "activity_id": info.activity_id,
                "workflow_run_id": info.workflow_run_id, "trace_id": trace_id(request["message_id"]),
                "provider_id": result.get("id"), "provider_model": result.get("model"),
                "usage": {key: usage[key] for key in ("prompt_tokens", "completion_tokens", "total_tokens") if key in usage},
                "start_ns": started, "end_ns": ended, "error": error,
            })
        if not pin or pin.manifest.get("export_generations") != "coordinator":
            await observe_generation(request, result, started, ended, info, error, experiment)


def data_root() -> Path:
    return Path(os.environ.get("PERSONAL_HUB_DATA", "~/.personal-agent-hub")).expanduser().resolve()


@activity.defn
async def read_document(name: str) -> str:
    if Path(name).name != name or Path(name).suffix.lower() not in {".txt", ".md"}:
        raise ApplicationError("Enter a .txt or .md filename from inbox", non_retryable=True)
    inbox = data_root() / "inbox"
    # A single regular file inside the trusted inbox. Refuse symlinks and devices.
    path = inbox / name
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise ApplicationError("Cannot open input file in inbox", non_retryable=True) from exc
    with os.fdopen(fd, "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ApplicationError("Input must be a regular file", non_retryable=True)
        data = source.read(65537)
    if len(data) > 65536:
        raise ApplicationError("Input exceeds 64 KiB", non_retryable=True)
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ApplicationError("Input must be UTF-8", non_retryable=True) from exc


@activity.defn
async def organize_document(text: str) -> str:
    lines = list(dict.fromkeys(line.strip() for line in text.splitlines() if line.strip()))
    if not lines:
        raise ApplicationError("Document is empty", non_retryable=True)
    return "# 资料整理\n\n" + "\n".join("- " + line for line in lines) + "\n"


@activity.defn
async def save_report(report: str) -> str:
    folder = data_root() / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha256(report.encode()).hexdigest() + ".md"
    with tempfile.NamedTemporaryFile(dir=folder, mode="w", encoding="utf-8", delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(report)
            out.flush()
            os.fsync(out.fileno())
            tmp.replace(folder / name)
        finally:
            tmp.unlink(missing_ok=True)
    return str(folder / name)
