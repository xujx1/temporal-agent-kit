"""Local skill bindings and private evaluation cases, linked to Langfuse by opaque references."""

import json
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import uuid4

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StringConstraints, model_validator

router = APIRouter(prefix="/api/evaluations")
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
Scorer = Literal["policy_reply", "label_exact", "text_exact"]
_voc = json.loads(Path(__file__).with_name("voc_product_skill.json").read_text())
VOC_AGENT = _voc["agent"]
VOC = {
    "skill": _voc["skill"]["name"],
    "prompt": _voc["skill"]["prompt"],
    "dataset": _voc["skill"]["dataset"],
    "scorer": "label_exact",
}


class Binding(BaseModel):
    skill: Name
    prompt: Name
    dataset: Name
    scorer: Scorer


class Case(BaseModel):
    input: str = Field(min_length=1)
    expected: str


class Dataset(BaseModel):
    name: Name
    items: list[Case] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_inputs(self):
        if len({item.input for item in self.items}) != len(self.items):
            raise ValueError("Each input must appear once in an import")
        return self


@contextmanager
def database():
    root = Path(os.getenv("PERSONAL_HUB_DATA", "~/.personal-agent-hub")).expanduser()
    folder = root / "evaluation-studio"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / "bindings.sqlite3"
    os.close(os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600))
    with closing(sqlite3.connect(path, timeout=30)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS bindings (
                agent TEXT, skill TEXT, prompt TEXT NOT NULL, dataset TEXT, scorer TEXT NOT NULL,
                PRIMARY KEY (agent, skill, dataset)
            );
            CREATE TABLE IF NOT EXISTS datasets (
                name TEXT PRIMARY KEY, owner TEXT NOT NULL, cloud_id TEXT
            );
            CREATE TABLE IF NOT EXISTS cases (
                dataset TEXT NOT NULL, input TEXT NOT NULL, expected TEXT NOT NULL,
                ref TEXT UNIQUE NOT NULL, id TEXT UNIQUE NOT NULL, published INTEGER NOT NULL,
                UNIQUE (dataset, input)
            );
        """)
        yield conn


@contextmanager
def cloud():
    try:
        base = os.environ["LANGFUSE_BASE_URL"].rstrip("/") + "/api/public/"
        auth = os.environ["LANGFUSE_PUBLIC_KEY"], os.environ["LANGFUSE_SECRET_KEY"]
    except KeyError as exc:
        raise HTTPException(503, "Langfuse connection is not configured") from exc
    with httpx.Client(base_url=base, auth=auth, timeout=30) as client:
        yield client


def request(client, method, path, *, optional=False, **kwargs):
    try:
        result = client.request(method, path, **kwargs)
        if optional and result.status_code == 404:
            return None
        result.raise_for_status()
        return result.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, "Langfuse could not complete the request") from exc


def pages(client, path, **params):
    page = 1
    while True:
        result = request(client, "GET", path, params={**params, "page": page, "limit": 100})
        yield from result["data"]
        if page >= result["meta"]["totalPages"]:
            return
        page += 1


def hosted_dataset(client, name):
    if name in (".", ".."):
        raise HTTPException(422, "Invalid dataset name")
    return request(client, "GET", "v2/datasets/" + quote(name, safe=""), optional=True)


@router.get("/project")
def current_project():
    """Resolve the project used by this studio's evaluation credentials."""
    with cloud() as client:
        projects = request(client, "GET", "projects")["data"]
        if len(projects) != 1:
            raise HTTPException(409, "请为评测服务配置单个 Langfuse 项目的密钥。")
        project = projects[0]
        url = str(client.base_url.join("/project/" + quote(project["id"], safe="")))
        return {"id": project["id"], "name": project["name"], "url": url}


@router.get("/catalog")
def catalog():
    with cloud() as client:
        return {
            "prompts": sorted({item["name"] for item in pages(client, "v2/prompts")}),
            "datasets": sorted({item["name"] for item in pages(client, "v2/datasets")}),
        }


@router.get("/bindings/{agent}")
def list_bindings(agent: Name):
    with database() as conn:
        rows = [dict(row) for row in conn.execute(
            "SELECT skill, prompt, dataset, scorer FROM bindings WHERE agent=? ORDER BY skill,dataset",
            (agent,),
        )]
    if agent == VOC_AGENT:
        rows.append(VOC.copy())
    return {"bindings": rows}


def get_binding(agent: str, skill: str, dataset: str | None = None) -> dict[str, str]:
    rows = [row for row in list_bindings(agent)["bindings"]
            if row["skill"] == skill and (dataset is None or row["dataset"] == dataset)]
    if not rows:
        raise HTTPException(404, "Skill binding not found")
    if len(rows) != 1:
        raise HTTPException(409, "Select a dataset for this skill")
    return rows[0]


@router.post("/bindings/{agent}")
def bind(agent: Name, binding: Binding):
    with cloud() as client:
        if not any(row["name"] == binding.prompt for row in pages(client, "v2/prompts", name=binding.prompt)):
            raise HTTPException(422, "Prompt does not exist in Langfuse")
        if hosted_dataset(client, binding.dataset) is None:
            raise HTTPException(422, "Dataset does not exist in Langfuse")
    if (agent, binding.skill, binding.dataset) == (VOC_AGENT, VOC["skill"], VOC["dataset"]):
        if binding.model_dump() != VOC:
            raise HTTPException(409, "The installed VOC binding is managed by its agent")
    else:
        with database() as conn:
            conn.execute("""
                INSERT INTO bindings VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(agent,skill,dataset) DO UPDATE SET prompt=excluded.prompt, scorer=excluded.scorer
            """, (agent, binding.skill, binding.prompt, binding.dataset, binding.scorer))
    return list_bindings(agent)


def load_cases(name: str) -> list[dict[str, str]]:
    """Return the locally published rows and their hosted item ids, in import order."""
    with database() as conn:
        rows = conn.execute("""
            SELECT id, ref, input, expected FROM cases WHERE dataset=? AND published=1 ORDER BY rowid
        """, (name,)).fetchall()
    if not rows:
        raise HTTPException(404, "This dataset has no published local cases")
    return [dict(row) for row in rows]


@router.get("/datasets")
def get_dataset(name: Name):
    if name == VOC["dataset"]:
        from skill_eval_voc import voc_cases

        try:
            rows = voc_cases()
        except (FileNotFoundError, KeyError) as exc:
            raise HTTPException(404, "The installed VOC dataset is unavailable on this machine") from exc
    else:
        rows = load_cases(name)
    return {"name": name, "items": [{k: row[k] for k in ("ref", "input", "expected")} for row in rows]}


def write_by_id(client, tool, arguments):
    """Langfuse MCP supports id-addressed writes. REST dataset creation upserts by name."""
    envelope = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": tool, "arguments": arguments}}
    try:
        response = client.post("mcp", json=envelope, headers={
            "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-03-26",
        })
        response.raise_for_status()
        if response.headers.get("content-type", "").startswith("text/event-stream"):
            messages = [json.loads(line[5:]) for line in response.iter_lines() if line.startswith("data:")]
            reply = next(message for message in messages if message.get("id") == envelope["id"])
        else:
            reply = response.json()
        if "result" not in reply or reply["result"].get("isError"):
            raise ValueError("Rejected write")
    except (httpx.HTTPError, ValueError, StopIteration) as exc:
        raise HTTPException(502, f"Langfuse could not complete {tool}") from exc


def check_owner(remote, local):
    metadata = remote.get("metadata")
    if (not isinstance(metadata, dict) or metadata.get("evaluationStudioOwner") != local["owner"]
            or remote.get("name") != local["name"] or not remote.get("id")
            or remote["id"] != (local["cloud_id"] or local["owner"])):
        raise HTTPException(409, "This hosted dataset is managed elsewhere")


def sync_item(client, cloud_id, row):
    remote = request(client, "GET", "dataset-items/" + row["id"], optional=True)
    ref = {"ref": row["ref"]}
    if remote is None:
        write_by_id(client, "upsertDatasetItem", {"datasetId": cloud_id, "id": row["id"], "input": ref})
        remote = request(client, "GET", "dataset-items/" + row["id"])
    if (remote.get("id") != row["id"] or remote.get("datasetId") != cloud_id
            or remote.get("input") != ref or remote.get("expectedOutput") is not None
            or remote.get("status") != "ACTIVE"):
        raise HTTPException(409, "Hosted item differs from its local reference")


@router.post("/datasets")
def import_dataset(dataset: Dataset):
    """Merge inputs, update matching expectations, and publish references only."""
    name = dataset.name
    if name == VOC["dataset"]:
        raise HTTPException(409, "The VOC dataset is managed by its agent")
    with cloud() as client, database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        local = conn.execute("SELECT * FROM datasets WHERE name=?", (name,)).fetchone()
        remote = hosted_dataset(client, name)
        if remote is not None:
            if local is None:
                raise HTTPException(409, "This hosted dataset is managed elsewhere")
            check_owner(remote, local)
        elif local and local["cloud_id"]:
            raise HTTPException(409, "The previously linked hosted dataset is missing")

        if local is None:
            conn.execute("INSERT INTO datasets(name, owner) VALUES (?, ?)", (name, str(uuid4())))
        # Persist opaque IDs before their first cloud write so a lost response can be retried.
        for item in dataset.items:
            conn.execute("""
                INSERT INTO cases (dataset,input,expected,ref,id,published) VALUES (?, ?, ?, ?, ?, 0)
                ON CONFLICT(dataset,input) DO NOTHING
            """, (name, item.input, item.expected, str(uuid4()), str(uuid4())))
        conn.commit()

        conn.execute("BEGIN IMMEDIATE")
        local = conn.execute("SELECT * FROM datasets WHERE name=?", (name,)).fetchone()
        remote = hosted_dataset(client, name)
        if remote is None:
            if local["cloud_id"]:
                raise HTTPException(409, "The previously linked hosted dataset is missing")
            try:
                write_by_id(client, "upsertDataset", {
                    "name": name, "id": local["owner"], "metadata": {"evaluationStudioOwner": local["owner"]},
                })
            except HTTPException:
                # Distinguish a competing creator from an outage or a lost success response.
                remote = hosted_dataset(client, name)
                if remote is None:
                    raise
            else:
                remote = hosted_dataset(client, name)
            if remote is None:
                raise HTTPException(502, "New dataset is not yet available in Langfuse")
        check_owner(remote, local)
        rows = conn.execute("SELECT id, ref FROM cases WHERE dataset=? ORDER BY rowid", (name,)).fetchall()
        for row in rows:
            sync_item(client, remote["id"], row)
        conn.execute("UPDATE datasets SET cloud_id=? WHERE name=?", (remote["id"], name))
        conn.execute("UPDATE cases SET published=1 WHERE dataset=?", (name,))
        conn.executemany("UPDATE cases SET expected=? WHERE dataset=? AND input=?",
                         [(item.expected, name, item.input) for item in dataset.items])
    return {"name": name, "count": len(rows)}
