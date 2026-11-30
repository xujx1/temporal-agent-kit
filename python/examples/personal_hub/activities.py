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

from examples.personal_hub.observability import observe_generation
from temporal_agent_kit import agent


class PolicyQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: Literal["damaged", "delivery", "general"]


@agent.activity_tool_defn(inherently_safe=True)
async def lookup_policy(topic: str) -> str:
    """Look up the approved wording for a customer review."""
    return {
        "damaged": "请客户通过订单客服提供破损照片和订单号，由客服核实处理。",
        "delivery": "请客户通过订单客服查询物流进度，避免承诺具体到货时间。",
        "general": "感谢反馈，如需协助请通过订单客服联系我们。",
    }[PolicyQuery(topic=topic).topic]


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
    model = os.environ.get("OPENAI_MODEL")
    if not all(os.environ.get(k) for k in ("OPENAI_MODEL", "OPENAI_API_KEY", "OPENAI_BASE_URL")):
        raise ApplicationError("Configure OPENAI_MODEL, OPENAI_API_KEY and OPENAI_BASE_URL", non_retryable=True)
    return Skill(**manifest, instructions=(folder / "SKILL.md").read_text(encoding="utf-8"), model=model)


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
    started = time.time_ns()
    result = {}
    error = None
    try:
        async with httpx.AsyncClient(timeout=60) as client:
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
        await observe_generation(request, result, started, time.time_ns(), info, error)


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
