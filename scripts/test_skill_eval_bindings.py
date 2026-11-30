"""Exercise the evaluation API with a private temporary database and a mock Langfuse project."""

import base64
import hashlib
import json
import sqlite3
from unittest.mock import patch

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import skill_eval_bindings as studio


class Project:
    def __init__(self):
        self.datasets = {}
        self.prompts = ["rules", "rules draft"]
        self.skills = {}
        self.items = {}
        self.writes = []
        self.lose_item_response = False
        self.competing_create = False

    def respond(self, request):
        for local_only in ("PRIVATE input", "PRIVATE expected", "PRIVATE revised"):
            assert local_only not in request.content.decode()
            assert local_only not in str(request.url)
        path = request.url.path.removeprefix("/api/public/")
        if path == "mcp":
            payload = json.loads(request.content)
            params = payload["params"]
            self.writes.append(params)
            args = params["arguments"]
            if params["name"] == "upsertDataset":
                if self.competing_create:
                    self.datasets[args["name"]] = {"id": "foreign", "name": args["name"], "metadata": {}}
                existing = self.datasets.get(args["name"])
                if existing and existing["id"] != args["id"]:
                    return httpx.Response(200, json={"result": {"isError": True}})
                self.datasets[args["name"]] = args
            else:
                assert params["name"] == "upsertDatasetItem"
                assert set(args) == {"id", "datasetId", "input"}
                assert set(args["input"]) == {"ref"}
                self.items[args["id"]] = {**args, "status": "ACTIVE"}
                if self.lose_item_response:
                    self.lose_item_response = False
                    raise httpx.ReadTimeout("lost reply to completed write")
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                                  text='event: message\ndata: {"id":1,"result":{"content":[]}}\n\n')
        assert request.method == "GET"
        if path == "skills":
            names = sorted(n for n in self.skills if n == request.url.params.get("name", n))
            page = int(request.url.params["page"])
            return httpx.Response(200, json={
                "data": [{"name": n, "latestVersion": max(self.skills[n]), "productionVersion": None}
                         for n in names[page - 1:page]], "meta": {"totalPages": len(names)},
            })
        if path.startswith("skills/"):
            name = path.removeprefix("skills/")
            version = int(request.url.params["version"])
            result = self.skills.get(name, {}).get(version)
            if result is None:
                return httpx.Response(404)
            if "includeContent" in request.url.params:
                assert request.url.params["includeContent"] == "true"
                return httpx.Response(200, json=result)
            return httpx.Response(200, json={"name": name, "version": version, "files": []})
        if path in ("v2/prompts", "v2/datasets"):
            names = self.prompts if path == "v2/prompts" else list(self.datasets)
            if "name" in request.url.params:
                names = [n for n in names if request.url.params["name"] in n]
            page = int(request.url.params["page"])
            # Return small pages so that even this fixture exercises pagination.
            return httpx.Response(200, json={
                "data": [{"name": n} for n in names[page - 1:page]], "meta": {"totalPages": len(names)},
            })
        if path.startswith("v2/datasets/"):
            result = self.datasets.get(path.removeprefix("v2/datasets/"))
        else:
            assert path.startswith("dataset-items/")
            result = self.items.get(path.removeprefix("dataset-items/"))
        return httpx.Response(200, json=result) if result else httpx.Response(404)


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("PERSONAL_HUB_DATA", str(tmp_path))
    project = Project()
    app = FastAPI()
    app.include_router(studio.router)
    def connect():
        return httpx.Client(base_url="https://langfuse.invalid/api/public/",
                            transport=httpx.MockTransport(project.respond))
    with patch.object(studio, "cloud", connect), TestClient(app, base_url="http://local/api/evaluations/") as client:
        yield client, project


def dataset(name="folder/cases", inp="PRIVATE input", expected="PRIVATE expected"):
    return {"name": name, "items": [{"input": inp, "expected": expected}]}


def skill_file(path, content):
    digest = hashlib.sha256(content.encode()).digest()
    return {"path": path, "content": content, "sha256Hash": base64.b64encode(digest).decode()}


def test_managed_skill_catalog_lists_versions_across_pages_and_deleted_revisions(api):
    client, project = api
    assert client.get("managed-skills").json() == {"skills": []}
    project.skills = {"z": {1: {}, 3: {}}, "a": {2: {}}}
    assert client.get("managed-skills").json() == {"skills": [
        {"name": "a", "versions": [2]}, {"name": "z", "versions": [1, 3]},
    ]}
    assert client.get("catalog").json() == {"prompts": project.prompts, "datasets": []}


def test_managed_skill_version_verifies_all_file_contents(api):
    _, project = api
    root = skill_file("SKILL.md", "---\nname: guide\n---\r\n 说明。\n")
    attachment = skill_file("refs/guide.txt", "  examples\r\n")
    skill = {"name": "guide", "version": 2, "files": [attachment, root]}
    project.skills = {"guide": {2: skill}}
    with studio.cloud() as client:
        assert studio.load_managed_skill(client, "guide", 2) == {
            **skill, "text": root["content"],
        }
        attachment["content"] += "!"
        with pytest.raises(HTTPException, match="SHA-256"):
            studio.load_managed_skill(client, "guide", 2)
        skill["files"] = [skill_file("refs/a.md", "ok")]
        with pytest.raises(HTTPException, match="SKILL.md"):
            studio.load_managed_skill(client, "guide", 2)
        skill["files"] = [root, root]
        with pytest.raises(HTTPException):
            studio.load_managed_skill(client, "guide", 2)
        skill["files"] = [root]
        skill["version"] = 3
        with pytest.raises(HTTPException):
            studio.load_managed_skill(client, "guide", 2)
        with pytest.raises(HTTPException) as missing:
            studio.load_managed_skill(client, "guide", 9)
        assert missing.value.status_code == 404


def test_managed_binding_migrates_legacy_rows_without_changing_their_response(api, tmp_path):
    client, project = api
    folder = tmp_path / "evaluation-studio"
    folder.mkdir()
    legacy = {"skill": "adapter", "prompt": "rules", "dataset": "cases", "scorer": "label_exact"}
    with sqlite3.connect(folder / "bindings.sqlite3") as conn:
        conn.execute("""CREATE TABLE bindings (
            agent TEXT, skill TEXT, prompt TEXT NOT NULL, dataset TEXT, scorer TEXT NOT NULL,
            PRIMARY KEY (agent,skill,dataset))""")
        conn.execute("INSERT INTO bindings VALUES (?,?,?,?,?)", ("demo", *legacy.values()))
    assert client.get("bindings/demo").json()["bindings"] == [legacy]
    project.datasets["cases"] = {"name": "cases", "id": "cases"}
    project.skills["managed"] = {1: {}}
    binding = {**legacy, "instruction_source": "skill", "prompt": "managed"}
    assert client.post("bindings/demo", json={**binding, "prompt": "rules"}).status_code == 422
    assert client.post("bindings/demo", json=binding).json()["bindings"] == [binding]
    assert studio.get_binding("demo", "adapter", "cases") == binding
    assert client.post("bindings/demo", json={**legacy, "instruction_source": "prompt"}).json()["bindings"] == [legacy]
    assert client.post("bindings/demo", json=legacy).json()["bindings"] == [legacy]
    assert project.writes == []


def test_registration_resolves_only_the_connected_project(api):
    client, _ = api
    with patch.object(studio, "request", return_value={"data": [
        {"id": "project-1", "name": "temporal", "organization": {"id": "private"}}
    ]}) as lookup:
        assert client.get("project").json() == {
            "id": "project-1", "name": "temporal", "url": "https://langfuse.invalid/project/project-1",
        }
        assert lookup.call_args.args[1:] == ("GET", "projects")
        lookup.return_value = {"data": []}
        assert client.get("project").status_code == 409


def test_import_merge_and_private_readback(api):
    client, project = api
    rows = dataset()
    response = client.post("datasets", json=rows)
    assert response.json() == {"name": rows["name"], "count": 1}
    first, = studio.load_cases(rows["name"])
    assert project.items[first["id"]]["input"] == {"ref": first["ref"]}
    client.post("datasets", json=dataset(expected="PRIVATE revised")).raise_for_status()
    assert len(project.writes) == 2
    assert studio.load_cases(rows["name"]) == [{**first, "expected": "PRIVATE revised"}]
    assert client.post("datasets", json=dataset(inp="second")).json()["count"] == 2
    retrieved = client.get("datasets", params={"name": rows["name"]}).json()["items"]
    assert retrieved[0] == {"input": "PRIVATE input", "expected": "PRIVATE revised", "ref": first["ref"]}
    assert retrieved[1]["ref"] != first["ref"]
    assert client.get("datasets", params={"name": "unknown"}).status_code == 404


def test_recovers_lost_cloud_write_without_replacing_items(api):
    client, project = api
    project.lose_item_response = True
    assert client.post("datasets", json=dataset()).status_code == 502
    assert client.get("datasets", params={"name": "folder/cases"}).status_code == 404
    client.post("datasets", json=dataset()).raise_for_status()
    assert len(project.writes) == 2
    assert len(studio.load_cases("folder/cases")) == 1


def test_foreign_dataset_and_conflicting_reference_are_preserved(api):
    client, project = api
    project.datasets["foreign"] = {"id": "foreign", "name": "foreign"}
    assert client.post("datasets", json=dataset("foreign")).status_code == 409
    assert client.post("datasets", json=dataset(studio.VOC["dataset"])).status_code == 409
    assert not project.writes
    client.post("datasets", json=dataset()).raise_for_status()
    row, = studio.load_cases("folder/cases")
    project.items[row["id"]]["input"] = {"ref": "replaced upstream"}
    assert client.post("datasets", json=dataset(expected="PRIVATE revised")).status_code == 409
    assert studio.load_cases("folder/cases") == [row]
    assert project.items[row["id"]]["input"] == {"ref": "replaced upstream"}
    del project.datasets["folder/cases"]
    assert client.post("datasets", json=dataset()).status_code == 409
    assert len(project.writes) == 2


def test_name_race_cannot_adopt_external_dataset(api):
    client, project = api
    project.competing_create = True
    assert client.post("datasets", json=dataset()).status_code == 409
    assert client.post("datasets", json=dataset()).status_code == 409
    assert project.datasets["folder/cases"] == {"id": "foreign", "name": "folder/cases", "metadata": {}}
    assert not project.items


def test_multiple_bindings_validate_remote_names_and_persist(api):
    client, project = api
    for name in ("one", "two", studio.VOC["dataset"]):
        project.datasets[name] = {"name": name, "id": name}
    project.prompts.append(studio.VOC["prompt"])
    res = client.get("catalog").json()
    assert res == {"prompts": sorted(project.prompts), "datasets": sorted(project.datasets)}
    row = {"skill": "reply", "prompt": "rules", "dataset": "one", "scorer": "text_exact"}
    assert client.post("bindings/demo", json={**row, "prompt": "rule"}).status_code == 422
    assert client.post("bindings/demo", json={**row, "dataset": "missing"}).status_code == 422
    assert client.post("bindings/demo", json={**row, "scorer": "unsupported"}).status_code == 422
    assert client.get("bindings/demo").json()["bindings"] == []
    client.post("bindings/demo", json=row).raise_for_status()
    assert studio.get_binding("demo", "reply") == row
    client.post("bindings/demo", json={**row, "dataset": "two"}).raise_for_status()
    changed = {**row, "prompt": "rules draft", "scorer": "policy_reply"}
    assert len(client.post("bindings/demo", json=changed).json()["bindings"]) == 2
    assert studio.get_binding("demo", "reply", "one") == changed
    with pytest.raises(HTTPException) as error:
        studio.get_binding("demo", "reply")
    assert error.value.status_code == 409
    endpoint = f"bindings/{studio.VOC_AGENT}"
    assert client.get(endpoint).json()["bindings"] == [studio.VOC]
    assert client.post(endpoint, json=studio.VOC).json()["bindings"] == [studio.VOC]
    assert client.post(endpoint, json={**studio.VOC, "instruction_source": "prompt"}).json()["bindings"] == [studio.VOC]
    assert client.post(endpoint, json={**studio.VOC, "prompt": "rules"}).status_code == 409
    assert project.writes == []


def test_voc_preview_uses_existing_local_source(api, tmp_path, monkeypatch):
    client, project = api
    monkeypatch.setenv("VOC_EVAL_SOURCE", str(tmp_path))
    (tmp_path / "inputs.json").write_text(json.dumps([{"process_id": 4, "display_review_body": "PRIVATE input"}]))
    (tmp_path / "local-gold.json").write_text(json.dumps({"4": {"expected": "PRIVATE expected"}}))
    response = client.get("datasets", params={"name": studio.VOC["dataset"]})
    response.raise_for_status()
    case, = response.json()["items"]
    assert case == {"ref": case["ref"], "input": "PRIVATE input", "expected": "PRIVATE expected"}
    assert not project.writes
