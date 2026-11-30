"""Offline paired evaluation. Expected answers are available only to the scorer."""

import hashlib
import json
from dataclasses import asdict, dataclass


def digest(value: object) -> str:
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


@dataclass(frozen=True)
class Review:
    id: str
    text: str
    channel: str


@dataclass(frozen=True)
class Prediction:
    label: str
    evidence: str


@dataclass(frozen=True)
class ArmInput:
    release: str
    prompt: str
    catalog: dict[str, list[str]]
    reviews: list[Review]
    recordings: dict[str, Prediction]


@dataclass(frozen=True)
class ArmResult:
    release: str
    manifest_digest: str
    workflow_id: str
    predictions: dict[str, Prediction]


@dataclass(frozen=True)
class Experiment:
    experiment_id: str
    dataset_digest: str
    expected: dict[str, str]
    a: ArmResult
    b: ArmResult


def lookup_labels(channel: str, catalog: dict[str, list[str]]) -> list[str]:
    """Return the ordered leaf labels available for this channel."""
    return catalog[channel]


def evaluate(spec: ArmInput, execution_id: str) -> ArmResult:
    predictions = {}
    for case in spec.reviews:
        labels = lookup_labels(case.channel, spec.catalog)
        request = {"prompt": spec.prompt, "text": case.text, "labels": labels}
        prediction = spec.recordings[digest(request)]
        if prediction.label not in labels or not prediction.evidence or prediction.evidence not in case.text:
            raise ValueError(f"Invalid recorded prediction for {case.id}")
        if case.id in predictions:
            raise ValueError(f"Duplicate case {case.id}")
        predictions[case.id] = prediction
    return ArmResult(spec.release, digest(asdict(spec)), execution_id, predictions)


def report(result: Experiment) -> str:
    cases = result.expected
    if not cases or result.a.predictions.keys() != cases.keys() or result.b.predictions.keys() != cases.keys():
        raise ValueError("Incomplete experiment; paired scores unavailable")
    a_correct = b_correct = fixed = regressed = flipped = 0
    rows = []
    for case_id, gold in cases.items():
        a, b = result.a.predictions[case_id], result.b.predictions[case_id]
        a_correct += int(a.label == gold)
        b_correct += int(b.label == gold)
        fixed += int(a.label != gold and b.label == gold)
        regressed += int(a.label == gold and b.label != gold)
        flipped += int(a.label != b.label)
        rows.append(f"| {case_id} | {gold} | {a.label}（{a.evidence}） | {b.label}（{b.evidence}） |")
    n = len(cases)
    return "\n".join([
        "### VOC 合成评测 · 固定响应回放",
        f"实验 ID：`{result.experiment_id}`",
        f"数据集摘要：`{result.dataset_digest[:16]}`",
        f"A（{result.a.release}） {a_correct}/{n}，B（{result.b.release}） {b_correct}/{n}。",
        f"修正 {fixed} 条，退化 {regressed} 条，逐例翻转 {flipped}/{n}（{flipped/n:.1%}）。",
        "", "| 样本 | 人工答案 | A 预测与证据 | B 预测与证据 |", "|---|---|---|---|",
        *rows, "", f"A 执行：`{result.a.workflow_id}` · `{result.a.manifest_digest[:16]}`",
        f"B 执行：`{result.b.workflow_id}` · `{result.b.manifest_digest[:16]}`",
        "以上分数用于校验实验流程。真实 VOC 准确率待实测。",
    ])
