"""Live smoke test for the local private hub, including Langfuse read-back."""

import base64
import hashlib
import json
import os
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen


API = "http://127.0.0.1:8000/api"


def api(path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = Request(API + path, data, headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=120) as response:
        return json.load(response)


def submit(workflow_type, text):
    session = api("/sessions", {"agent_workflow_type": workflow_type})["workflow_id"]
    try:
        receipt = api("/messages", {"session_id": session, "request_id": uuid.uuid4().hex,
                                    "message": {"type": "ask", "payload": {"text": text}}})
        message = receipt["message_id"]
        events = []
        with urlopen(API + "/attach?" + urlencode({"session_id": session}), timeout=180) as stream:
            for line in stream:
                if not line.startswith(b"data:"):
                    continue
                event = json.loads(line[5:])
                events.append(event)
                if event.get("message_id") == message:
                    if event.get("type") == "message_handler_error":
                        raise RuntimeError(f"{workflow_type} handler failed in session {session}")
                    if event.get("type") == "message_handler_end":
                        return message, events, event["output"]["text"]
        raise RuntimeError("Event stream closed without a matching reply")
    finally:
        api("/sessions/" + session + "/close", {})


def check_observations(message, expected):
    trace = hashlib.sha256(message.encode()).hexdigest()[:32]
    base = os.environ.get("LANGFUSE_BASE_URL", "https://jp.cloud.langfuse.com").rstrip("/")
    keys = os.environ["LANGFUSE_PUBLIC_KEY"] + ":" + os.environ["LANGFUSE_SECRET_KEY"]
    query = urlencode({"traceId": trace, "type": "GENERATION"})
    req = Request(base + "/api/public/v2/observations?" + query,
                  headers={"Authorization": "Basic " + base64.b64encode(keys.encode()).decode()})
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        with urlopen(req, timeout=12) as response:
            records = json.load(response)["data"]
        if len({row["id"] for row in records if row["traceId"] == trace}) == expected:
            print(f"Langfuse verified {expected} generations, trace {trace}")
            return
        time.sleep(2)
    raise RuntimeError(f"Missing Langfuse generations for trace {trace}")


def main():
    data = Path(os.environ.get("PERSONAL_HUB_DATA", "~/.personal-agent-hub")).expanduser().resolve()
    agents = {agent["workflow_type"] for agent in api("/agents")["agents"]}
    assert {"DocumentReportV1", "ReviewReplyV1"} <= agents
    inbox = data / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    source = inbox / f"smoke-{uuid.uuid4().hex}.txt"
    try:
        source.write_text("核对包装\n安排回访\n核对包装\n", encoding="utf-8")
        _, steps, reply = submit("DocumentReportV1", source.name)
        body = "# 资料整理\n\n- 核对包装\n- 安排回访\n"
        report = data / "reports" / (hashlib.sha256(body.encode()).hexdigest() + ".md")
        assert body in reply and str(report) in reply
        assert report.read_text(encoding="utf-8") == body
        stages = [op.get("value") for e in steps if e["type"] == "state_patch"
                  for op in e["ops"] if op.get("path") == "/stage"]
        assert stages == ["开始", "读取资料", "整理条目", "写入文件", "完成"], stages
        print("DocumentReportV1 verified console progress and report bytes")
    finally:
        source.unlink(missing_ok=True)
    message, events, draft = submit("ReviewReplyV1", "测试评价：收到的包装压坏了，请问如何处理？")
    types = [event["type"] for event in events if event.get("message_id") == message]
    assert draft.strip() and "tool_end" in types
    expected = types.count("model_interaction_ended")
    assert expected >= 2
    print("ReviewReplyV1 verified policy lookup and final reply")
    check_observations(message, expected)


if __name__ == "__main__":
    main()
