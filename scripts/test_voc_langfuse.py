"""Regression coverage for the local-only label and hosted dataset boundary."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from voc_langfuse import DATASET, PROMPT, digest, freeze, uid


class FreezeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "source"
        self.dest = Path(tmp.name) / "output"
        self.source.mkdir()
        self.dest.mkdir()
        self.body = "local original review"
        self.gold = "local human label"
        row = {"process_id": 9, "display_review_body": self.body}
        for name, obj in [("inputs", [row]), ("local-gold", {"9": {"expected": self.gold}}),
                          ("tags", []), ("leaves", {})]:
            (self.source / (name + ".json")).write_text(json.dumps(obj))
        self.item = {"id": "item-1", "datasetId": "dataset-1", "status": "ACTIVE",
                     "input": {"ref": uid(DATASET, digest(self.body), 9)}}
        self.versions = []

    def respond(self, request):
        self.assertEqual(request.method, "GET")
        self.assertNotIn(self.body, str(request.url))
        self.assertNotIn(self.gold, str(request.url))
        if request.url.path.endswith("/dataset-items"):
            payload = {"data": [self.item], "meta": {"totalItems": 1}}
        elif request.url.path.endswith("/" + PROMPT):
            version = int(request.url.params["version"])
            self.versions.append(version)
            payload = {"version": version, "type": "text", "prompt": "cloud rules " + str(version)}
        else:
            payload = {"id": "dataset-1"}
        return httpx.Response(200, json=payload)

    def run_freeze(self):
        client = httpx.Client(base_url="https://example.invalid/", transport=httpx.MockTransport(self.respond))
        with patch("voc_langfuse.cloud", return_value=client):
            freeze(self.source, [4, 7], self.dest)

    def test_real_version_numbers_and_local_reference(self):
        self.run_freeze()
        self.assertEqual(self.versions, [4, 7])
        self.assertEqual((self.dest / "B.txt").read_text(), "cloud rules 7")
        manifest = json.loads((self.dest / "manifest.json").read_text())
        self.assertEqual(manifest["items"][0]["case"], 9)
        self.assertEqual(manifest["versions"]["B"]["sha256"], digest("cloud rules 7"))

    def test_dataset_drift_stops_before_prompt_or_model(self):
        self.item["input"]["ref"] = "foreign"
        with self.assertRaisesRegex(ValueError, "Dataset drift"):
            self.run_freeze()
        self.assertFalse(self.versions)
        self.assertFalse((self.dest / "manifest.json").exists())


if __name__ == "__main__":
    unittest.main()
