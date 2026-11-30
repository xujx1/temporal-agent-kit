"""Langfuse resources and read-back for the real VOC experiment. No review text crosses this API."""

import hashlib
import json
import os
import time
import uuid
from pathlib import Path

import httpx

BINDING = json.loads(Path(__file__).with_name("voc_product_skill.json").read_text())
AGENT = BINDING["agent"]
WORKFLOW = BINDING["workflow_type"]
SKILL = BINDING["skill"]["name"]
PROMPT = BINDING["skill"]["prompt"]
DATASET = BINDING["skill"]["dataset"]
METRIC = BINDING["skill"]["score"]
ROOT = Path(os.environ.get("PERSONAL_HUB_DATA", "~/.personal-agent-hub")).expanduser() / AGENT


def digest(data):
    return hashlib.sha256(data.encode()).hexdigest()


def uid(*parts):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "/".join(map(str, parts))))


def read(path):
    return json.loads(path.read_text())


def save(path, value):
    tmp = path.with_name(f".{path.name}-{uuid.uuid4().hex}")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2))
    tmp.replace(path)


def cloud():
    return httpx.Client(base_url=os.environ["LANGFUSE_BASE_URL"].rstrip("/") + "/api/public/",
                        auth=(os.environ["LANGFUSE_PUBLIC_KEY"], os.environ["LANGFUSE_SECRET_KEY"]), timeout=30)


def fetch(client, path, *, optional=False, **params):
    for attempt in range(3):
        try:
            result = client.get(path, params=params)
            break
        except httpx.TransportError:
            if attempt == 2:
                raise
            time.sleep(attempt + 1)
    if optional and result.status_code == 404:
        return None
    result.raise_for_status()
    return result.json()


def post(client, path, payload, **kwargs):
    result = client.post(path, json=payload, **kwargs)
    result.raise_for_status()
    return result.json() if result.content else {}


def seed(source):
    """Create missing resources; preserve existing experiment versions and dataset items."""
    rows = read(source / "inputs.json")
    with cloud() as client:
        versions = []
        for arm in "AB":
            text = (source / f"{arm}.txt").read_text()
            label = "eval-" + digest(text)[:16]
            existing = fetch(client, f"v2/prompts/{PROMPT}", optional=True, label=label)
            if existing is None:
                existing = post(client, "v2/prompts", {"name": PROMPT, "type": "text", "prompt": text,
                                 "labels": [label], "config": {"agent": AGENT, "skill": SKILL}})
            if existing["prompt"] != text:
                raise ValueError("Prompt label no longer identifies the expected content")
            versions.append(existing["version"])
        dataset = fetch(client, f"v2/datasets/{DATASET}", optional=True)
        if dataset is None:
            dataset = post(client, "v2/datasets", {"name": DATASET, "description": "六条商品评价的匿名引用；原文与人工标签保存在本机。",
                           "metadata": {"agent": AGENT, "skill": SKILL}})
        for row in rows:
            ref = uid(DATASET, digest(row["display_review_body"]), row["process_id"])
            item_id = uid(DATASET, ref)
            item = fetch(client, f"dataset-items/{item_id}", optional=True)
            if item is None:
                item = post(client, "dataset-items", {"datasetName": DATASET, "id": item_id, "input": {"ref": ref}})
            if item["datasetId"] != dataset["id"] or item["input"] != {"ref": ref} or item.get("expectedOutput") is not None:
                raise ValueError("Dataset item conflicts with the local reference")
        return versions


def freeze(source, versions, dest):
    """Fetch explicit prompt versions and resolve hosted dataset references to local cases."""
    rows = read(source / "inputs.json")
    local = {uid(DATASET, digest(r["display_review_body"]), r["process_id"]): r for r in rows}
    with cloud() as client:
        dataset = fetch(client, f"v2/datasets/{DATASET}")
        listing = fetch(client, "dataset-items", datasetName=DATASET, limit=100)
        items = listing["data"]
        if (listing["meta"]["totalItems"] != len(rows) or len(items) != len(rows)
                or {i["input"]["ref"] for i in items} != set(local)):
            raise ValueError("Dataset drift: reconcile local references before starting inference")
        manifest = {"agent": AGENT, "skill": SKILL, "prompt": PROMPT, "dataset": dataset["id"],
                    "dataset_name": DATASET, "versions": {}, "items": []}
        for i in items:
            ref = i["input"]["ref"]
            if i["datasetId"] != dataset["id"] or i.get("status") != "ACTIVE":
                raise ValueError("Unexpected dataset membership or status")
            manifest["items"].append({"id": i["id"], "ref": ref, "case": local[ref]["process_id"],
                                      "version": i.get("validFrom") or i.get("updatedAt")})
        for arm, v in zip("AB", versions, strict=True):
            prompt = fetch(client, f"v2/prompts/{PROMPT}", version=v)
            if prompt["version"] != v or prompt["type"] != "text":
                raise ValueError("Prompt version mismatch")
            (dest / f"{arm}.txt").write_text(prompt["prompt"])
            manifest["versions"][arm] = {"number": v, "sha256": digest(prompt["prompt"])}
        for name in ["inputs.json", "tags.json", "leaves.json", "local-gold.json"]:
            (dest / name).write_bytes((source / name).read_bytes())
        manifest["files"] = {n: hashlib.sha256((dest / n).read_bytes()).hexdigest()
                             for n in ["inputs.json", "tags.json", "leaves.json", "local-gold.json"]}
        save(dest / "manifest.json", manifest)

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Register the two local VOC prompt snapshots and anonymous references")
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    print("Langfuse prompt versions", seed(args.source))
