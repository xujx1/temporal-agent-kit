"""Bridge the existing VOC tagging tool and its locally held taxonomy into the shared session runner."""

import hashlib
import json
import os
import re
from pathlib import Path

from voc_langfuse import AGENT, DATASET, SKILL, digest, read, save, uid


def builtin_voc(agent, binding):
    return agent == AGENT and binding["skill"] == SKILL and binding["dataset"] == DATASET


def source():
    return Path(os.environ["VOC_EVAL_SOURCE"])


def voc_cases():
    gold = read(source() / "local-gold.json")
    rows = []
    for c in read(source() / "inputs.json"):
        k = c["process_id"]
        text = c["display_review_body"]
        ref = uid(DATASET, digest(text), k)
        rows.append(
            {"id": uid(DATASET, ref), "ref": ref, "input": text, "expected": gold[str(k)]["expected"]}
        )
    return rows


def voc_fingerprints():
    from voc_agent import processing_current, integrated_prompt

    return {
        "skill_sha256": digest(
            Path(__file__).read_text()
            + Path(__file__).with_name("voc_skill_agent.py").read_text()
            + Path(integrated_prompt.__file__).read_text()
        ),
        "tool_sha256": hashlib.sha256(
            Path(processing_current.__file__).read_bytes()
            + (source() / "tags.json").read_bytes()
            + (source() / "leaves.json").read_bytes()
        ).hexdigest(),
    }


def stage_voc(folder, manifest):
    if manifest["skill"] != SKILL:
        raise ValueError("VOC Worker 不认识该 Skill")
    data = folder / "voc"
    data.mkdir(exist_ok=True)
    source_inputs = {}
    if builtin_voc(manifest["agent"], manifest):
        source_inputs = {
            uid(DATASET, digest(r["display_review_body"]), r["process_id"]): r
            for r in read(source() / "inputs.json")
        }
    rows, gold, items = [], {}, []
    for k, item in enumerate(manifest["items"], 1):
        original = source_inputs.get(item["ref"], {})
        rows.append(
            {
                **original,
                "display_review_body": item["input"],
                "process_id": k,
                "source_code": original.get("source_code", "Tiktok"),
            }
        )
        gold[str(k)] = {"expected": item["expected"]}
        items.append({"case": k, "ref": uid(DATASET, digest(item["input"]), k)})
    save(data / "inputs.json", rows)
    save(data / "local-gold.json", gold)
    for name in ("tags.json", "leaves.json"):
        (data / name).write_bytes((source() / name).read_bytes())
    versions = {}
    for arm, p in zip("AB", manifest["prompts"], strict=True):
        (data / f"{arm}.txt").write_text(p["text"])
        versions[arm] = {"sha256": p["sha256"], "number": p["version"]}
    save(
        data / "manifest.json",
        {
            "items": items,
            "versions": versions,
            "files": {
                name: digest((data / name).read_text())
                for name in ("tags.json", "leaves.json", "inputs.json", "local-gold.json")
            },
        },
    )


def execute_item(session, text, message, info, worker_hashes):
    from voc_skill_agent import tag

    match = re.fullmatch(r"eval-([0-9a-f-]{36})-([AB])", session)
    if not match:
        raise ValueError("无效评测会话")
    run, arm = match.groups()
    folder = (
        Path(os.environ.get("PERSONAL_HUB_DATA", "~/.personal-agent-hub")).expanduser()
        / "evaluation-studio"
        / "runs"
        / run
    )
    m = read(folder / "manifest.json")
    index = "AB".index(arm)
    pin = m["prompts"][index]
    if (
        m["agent"] != AGENT
        or m["skill"] != SKILL
        or m["arms"][index]["session"] != session
        or m["model"] != os.environ["OPENAI_MODEL"]
    ):
        raise ValueError("VOC 运行绑定已变更")
    if worker_hashes != voc_fingerprints() or any(m[k] != v for k, v in worker_hashes.items()):
        raise ValueError("VOC 代码与运行快照不匹配")
    if digest((folder / "voc" / f"{arm}.txt").read_text()) != pin["sha256"]:
        raise ValueError("实际 VOC Prompt 与运行快照不匹配")
    k = next(i for i, c in enumerate(m["items"], 1) if c["input"] == text)
    tag(folder / "voc", arm, k, info)
    result = read(folder / "voc" / f"{arm}-{k}.json")
    calls = [read(folder / "voc" / f"{arm}-{k}-{n}.call.json") for n in range(1, result["calls"] + 1)]
    save(folder / f"voc-calls-{message}.json", calls)
    save(folder / f"pin-{arm}.json", {**worker_hashes, "prompt_sha256": pin["sha256"], "model": m["model"]})
    return json.dumps({"hits": result["hits"]}, ensure_ascii=False)
