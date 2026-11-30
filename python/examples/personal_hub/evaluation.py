"""Local execution pins for review-reply evaluations. No provider or SDK dependencies."""

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

_SESSION = re.compile(r"eval-([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})-([AB])")


def review_fingerprints() -> dict[str, str]:
    """Fingerprint the installed worker sources, review skill resources and tool definition."""
    base = Path(__file__).parent
    files = (
        "activities.py", "evaluation.py", "observability.py", "worker.py", "workflow.py",
        "review_reply/manifest.toml", "review_reply/SKILL.md",
    )
    skill = hashlib.sha256()
    for name in files:
        content = (base / name).read_bytes()
        skill.update(name.encode() + b"\x00" + len(content).to_bytes(8, "big") + content)
    return {
        "skill_sha256": skill.hexdigest(),
        "tool_sha256": hashlib.sha256((base / "review_policy.py").read_bytes()).hexdigest(),
    }


@dataclass(frozen=True)
class ReviewPin:
    folder: Path
    manifest: dict
    arm: dict
    instructions: str
    receipt: dict


def load_review_pin(data_root: Path, session: str | None, fingerprints: dict[str, str]) -> ReviewPin | None:
    match = _SESSION.fullmatch(session or "")
    if not match:
        return None
    run, arm = match.groups()
    folder = data_root / "evaluation-studio" / "runs" / run
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if manifest["agent"] != "review-reply-v1" or manifest["skill"] != "review-reply":
        raise ValueError("Evaluation agent or skill differs from this worker")
    if fingerprints != review_fingerprints() or any(manifest[key] != value for key, value in fingerprints.items()):
        raise ValueError("Evaluation worker or tool fingerprint differs from the pinned release")
    arms = {entry["arm"]: entry for entry in manifest["arms"]}
    if (len(manifest["arms"]) != 2 or set(arms) != {"A", "B"} or
            any(entry["session"] != f"eval-{run}-{key}" for key, entry in arms.items())):
        raise ValueError("Evaluation sessions differ from the pinned run")
    index = ("A", "B").index(arm)
    prompt = manifest["prompts"][index]
    version = manifest["versions"][index]
    instructions = prompt["text"]
    digest = hashlib.sha256(instructions.encode()).hexdigest()
    if (type(version) is not int or version < 1 or prompt["version"] != version
            or not instructions.strip() or prompt["sha256"] != digest):
        raise ValueError("Evaluation prompt fails version or digest verification")
    for key in ("model", "prompt"):
        if not isinstance(manifest[key], str) or not manifest[key].strip():
            raise ValueError(f"Invalid evaluation {key}")
    receipt = {
        "run_id": run, "arm": arm, "session": session, "model": manifest["model"],
        "prompt": manifest["prompt"], "version": version, "prompt_sha256": digest, **fingerprints,
    }
    save_evidence(folder / f"pin-{arm}.json", receipt)
    return ReviewPin(folder, manifest, arms[arm], instructions, receipt)


def save_evidence(path: Path, record: dict) -> None:
    """Atomically publish one immutable record across concurrent sessions and retries."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as out:
        tmp = Path(out.name)
        try:
            json.dump(record, out, ensure_ascii=False, sort_keys=True)
            out.flush()
            os.fsync(out.fileno())
            try:
                os.link(tmp, path)
            except FileExistsError:
                if json.loads(path.read_text(encoding="utf-8")) != record:
                    raise ValueError(f"Conflicting evaluation evidence: {path.name}") from None
        finally:
            tmp.unlink(missing_ok=True)


def evidence_folder(run_dir, arm, message_id):
    if arm not in {"A", "B"} or not re.fullmatch(r"[A-Za-z0-9_-]+", message_id):
        raise ValueError("Invalid evaluation arm or message ID")
    return Path(run_dir) / "evidence" / arm / message_id


def read_review_evidence(run_dir, arm, message_id):
    files = evidence_folder(run_dir, arm, message_id).glob("*.json")
    return sorted((json.loads(p.read_text(encoding="utf-8")) for p in files), key=lambda r: r["start_ns"])
