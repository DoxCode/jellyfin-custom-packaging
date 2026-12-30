import json
import os
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

import yaml

import release
from sources import proof_name


class ReleaseTests(unittest.TestCase):
    def test_numeric_order(self):
        release.check_order("12.4-custom.1.10", {"stable": "a", "12.4-custom.1.9": "a"})
        for tag in ("12.4-custom.1.9", "12.4-custom.1.10"):
            with self.assertRaises(SystemExit):
                release.check_order(tag, {"12.4-custom.1.10": "b"})

    def test_refuse_unknown_stable(self):
        with self.assertRaises(SystemExit):
            release.check_order("12.4-custom.1.1", {"stable": "a"})

    def test_invalid_versions(self):
        for version in ("", "stable", "latest", "12.5-custom.1.1", "12.4-custom.0.1",
                        "12.4-custom.01.1", "12.4-custom.1.1\n", "12.4-custom.1.1;echo"):
            with self.subTest(version=version), self.assertRaises(SystemExit):
                release.number(version)

    @patch("release.api", return_value={"visibility": "public"})
    @patch("release.Path.read_text", return_value='{"repository":{"owner":{"type":"User"}}}')
    @patch.dict(os.environ, GITHUB_EVENT_PATH="event")
    def test_public_package_blocks_push(self, *_):
        with self.assertRaises(SystemExit):
            release.check_private()

    @patch("release.summary")
    @patch("release.api")
    @patch("release.Path.read_text")
    def test_previous_run_must_match(self, read, api, summary):
        sources = {"web": "a", "server": "b", "packaging": "c"}
        read.return_value = json.dumps(sources)
        runs = {"workflow_runs": [{"id": 4, "run_attempt": 2, "html_url": "test"}]}
        proof = proof_name(sources)
        for name, expired in ((proof + "-1", False), ("tested-a-other-2", False), (proof + "-2", True)):
            api.side_effect = [runs, {"artifacts": [{"name": name, "expired": expired}]}]
            with self.assertRaises(SystemExit):
                release.check_test()
        api.side_effect = [runs, {"artifacts": [{"name": proof + "-2", "expired": False}]}]
        release.check_test()
        self.assertIn("head_sha=c", api.call_args_list[-2].args[0])
        summary.assert_called_once()

    @patch.dict(os.environ, CUSTOM_VERSION="12.4-custom.1.1")
    @patch("release.check_private")
    @patch("release.check_test", side_effect=SystemExit)
    @patch("release.push")
    def test_missing_proof_prevents_push(self, push, *_):
        with self.assertRaises(SystemExit):
            release.main("push")
        push.assert_not_called()

    @patch("release.registry_headers", return_value={})
    @patch("release.registry")
    @patch("release.urlopen")
    @patch("release.wait_for_tag")
    @patch("release.summary")
    def test_promote_same_manifest_only(self, summary, wait, open_url, registry, _headers):
        response = MagicMock()
        response.headers = {"Docker-Content-Digest": "digest", "Content-Type": "application/test"}
        response.read.return_value = b"manifest"
        open_url.return_value.__enter__.return_value = response
        version = "12.4-custom.1.1"
        registry.return_value = {version: "other"}
        with self.assertRaises(SystemExit):
            release.promote(version, "digest")
        open_url.assert_called_once()
        registry.return_value = {version: "digest"}
        wait.return_value = {version: "digest", "stable": "digest"}
        release.promote(version, "digest")
        req = open_url.call_args.args[0]
        self.assertEqual(req.method, "PUT")
        self.assertEqual(req.full_url, release.ROOT + "manifests/stable")
        self.assertEqual(req.data, b"manifest")
        summary.assert_called_once()

    def test_workflow(self):
        workflow = Path(".github/workflows/publish-docker.yml")
        spec = yaml.load(workflow.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        self.assertEqual(list(spec["on"]), ["workflow_dispatch"])
        self.assertEqual(spec["on"]["workflow_dispatch"]["inputs"]["publish"]["default"], "false")
        jobs = spec["jobs"]
        self.assertEqual(spec["permissions"], {"contents": "read"})
        self.assertNotIn("permissions", jobs["test"])
        self.assertEqual(jobs["publish"]["if"], "inputs.publish")
        self.assertEqual(jobs["verify"]["needs"], "publish")
        self.assertEqual(jobs["test"]["steps"][2], jobs["publish"]["steps"][3])
        self.assertIn("docker amd64 --local", jobs["test"]["steps"][2]["run"])
