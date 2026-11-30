"""Snapshot fixtures and rebuild the local report index from completed Temporal results."""

import json
import os
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path

from temporalio import activity
from temporalio.service import RPCError, RPCStatusCode

from examples.voc_eval.evaluation import ArmInput, Experiment, Prediction, Review, digest, report


@dataclass(frozen=True)
class Snapshot:
    a: ArmInput
    b: ArmInput
    expected: dict[str, str]
    dataset_digest: str


@activity.defn
async def load_snapshot(releases: list[str]) -> Snapshot:
    folder = Path(__file__).parent / "fixtures"
    dataset = json.loads((folder / "cases.json").read_text(encoding="utf-8"))
    reviews = [Review(row["id"], row["text"], row["channel"]) for row in dataset]
    expected = {row["id"]: row["expected"] for row in dataset}
    arms = []
    for release in releases:
        if release not in {"v1", "v2"}:
            raise ValueError("Unknown synthetic release")
        spec = json.loads((folder / f"{release}.json").read_text(encoding="utf-8"))
        recordings = {key: Prediction(**value) for key, value in spec["recordings"].items()}
        arms.append(ArmInput(release, spec["prompt"], spec["catalog"], reviews, recordings))
    return Snapshot(*arms, expected, digest(dataset))


def index_report(result: Experiment) -> str:
    # The workflow result contains all the evidence. SQLite is only a rebuildable projection.
    body = report(result)
    checksum = digest(asdict(result))
    root = Path(os.environ.get("PERSONAL_HUB_DATA", "~/.personal-agent-hub")).expanduser()
    root.mkdir(exist_ok=True, parents=True)
    with closing(sqlite3.connect(root / "voc-experiments.sqlite3", timeout=10)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS reports (id TEXT PRIMARY KEY, checksum TEXT NOT NULL, body TEXT NOT NULL)")
        db.execute("INSERT INTO reports VALUES (?, ?, ?) ON CONFLICT(id) DO NOTHING",
                   (result.experiment_id, checksum, body))
        stored = db.execute("SELECT checksum, body FROM reports WHERE id=?", (result.experiment_id,)).fetchone()
        if stored != (checksum, body):
            raise ValueError("Stored report conflicts with Temporal evidence; review required")
    return body


@activity.defn
async def recent_experiments() -> str:
    executions = activity.client().list_workflows(
        "WorkflowType = 'SyntheticExperiment' AND ExecutionStatus = 'Completed'", limit=10
    )
    items = [f"- {run.start_time:%Y-%m-%d %H:%M UTC} · `报告 {run.id}`" async for run in executions]
    return "\n".join(["最近完成的合成实验", *items]) if items else "尚无已完成的合成实验。"


@activity.defn
async def read_report(experiment_id: str) -> str:
    handle = activity.client().get_workflow_handle(experiment_id, result_type=Experiment)
    try:
        result = await handle.result()
    except RPCError as exc:
        if exc.status == RPCStatusCode.NOT_FOUND:
            return "未找到该实验的 Temporal 记录。请核对实验 ID 或检查历史保留期。"
        raise
    if result.experiment_id != experiment_id:
        raise ValueError("Experiment identity mismatch")
    return index_report(result)
