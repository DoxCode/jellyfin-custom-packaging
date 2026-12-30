import json
import os
from pathlib import Path
import subprocess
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

    @patch("release.summary")
    @patch("release.api")
    def test_previous_run_must_match(self, api, summary):
        sources = {"web": "a" * 40, "server": "b" * 40, "packaging": "c" * 40}
        runs = {"workflow_runs": [{"id": 4, "run_attempt": 2, "html_url": "test"}]}
        proof = proof_name(sources)
        for name, expired in ((proof + "-1", False), ("tested-a-other-2", False), (proof + "-2", True)):
            api.side_effect = [runs, {"artifacts": [{"name": name, "expired": expired}]}]
            with self.assertRaises(SystemExit):
                release.check_test(sources)
        api.side_effect = [runs, {"artifacts": [{"name": proof + "-2", "expired": False}]}]
        release.check_test(sources)
        self.assertIn("head_sha=" + sources["packaging"], api.call_args_list[-2].args[0])
        summary.assert_called_once()

    @patch.dict(os.environ, CUSTOM_VERSION="12.4-custom.1.1")
    @patch("release.Path.read_text", return_value='{}')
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
        self.assertEqual(jobs["publish"]["if"], "inputs.publish && inputs.existing_digest == ''")
        self.assertEqual(jobs["verify"]["needs"], ["validate", "publish"])
        self.assertIn("needs.validate.result == 'success'", jobs["verify"]["if"])
        self.assertIn("inputs.existing_digest != '' && needs.publish.result == 'skipped'", jobs["verify"]["if"])
        self.assertEqual(jobs["verify"]["permissions"]["actions"], "read")
        self.assertEqual(jobs["test"]["steps"][2], jobs["publish"]["steps"][3])
        self.assertIn("docker amd64 --local", jobs["test"]["steps"][2]["run"])


class PublicVerificationTests(unittest.TestCase):
    version = "12.4-custom.1.1"
    digest = "sha256:" + "d" * 64

    def setUp(self):
        env = patch.dict(os.environ, EXPECTED_DIGEST=self.digest, EXPECTED_ID="tested", EXISTING_DIGEST="")
        env.start()
        self.addCleanup(env.stop)
        for name in ("wait_for_tag", "docker", "summary", "smoke", "promote", "login", "api", "push"):
            mock = patch.object(release, name)
            setattr(self, name, mock.start())
            self.addCleanup(mock.stop)
        run = patch("release.subprocess.run")
        self.run_docker = run.start()
        self.addCleanup(run.stop)
        self.wait_for_tag.return_value = {self.version: self.digest}
        self.info = {
            "Id": "tested",
            "RepoDigests": [f"{release.IMAGE}@{self.digest}"],
            "Config": {"Labels": {
                "org.opencontainers.image.source": "https://github.com/DoxCode/jellyfin-custom-packaging",
                "org.opencontainers.image.revision": "c" * 40,
                "io.doxcode.jellyfin-web.revision": "a" * 40,
                "io.doxcode.jellyfin-server.revision": "b" * 40,
            }},
        }
        self.docker.side_effect = lambda *_: json.dumps([self.info])

    def test_public_pull_with_empty_config(self):
        release.verify(self.version)
        self.login.assert_not_called()
        args = self.run_docker.call_args.args[0]
        self.assertEqual(args[:2], ["docker", "--config"])
        self.assertEqual(args[3:], ["pull", f"{release.IMAGE}:{self.version}"])
        self.assertTrue(self.run_docker.call_args.kwargs["check"])
        self.smoke.assert_called_once_with("tested")
        self.promote.assert_called_once_with(self.version, self.digest)

    def test_failed_anonymous_pull_never_falls_back_to_login(self):
        self.run_docker.side_effect = subprocess.CalledProcessError(1, ["docker", "pull"])
        with self.assertRaises(subprocess.CalledProcessError):
            release.verify(self.version)
        self.login.assert_not_called()
        self.promote.assert_not_called()

    def test_recovery_checks_original_proof_without_republishing(self):
        os.environ.update(EXISTING_DIGEST=self.digest, EXPECTED_DIGEST="", EXPECTED_ID="")
        proof = proof_name(release.image_sources(self.info))
        runs = {"workflow_runs": [{"id": 2, "run_attempt": 1, "html_url": "test"}]}
        self.api.side_effect = [runs, {"artifacts": [{"name": proof + "-1", "expired": False}]}]
        release.verify(self.version)
        self.assertIn("head_sha=" + "c" * 40, self.api.call_args_list[0].args[0])
        self.push.assert_not_called()
        self.smoke.assert_called_once_with("tested")
        self.promote.assert_called_once_with(self.version, self.digest)

    def test_recovery_without_proof_stops_before_execution(self):
        os.environ["EXISTING_DIGEST"] = self.digest
        self.api.return_value = {"workflow_runs": []}
        with self.assertRaises(SystemExit):
            release.verify(self.version)
        self.smoke.assert_not_called()
        self.promote.assert_not_called()

    def test_wrong_id_or_digest_blocks_promotion(self):
        self.info["Id"] = "other"
        with self.assertRaises(SystemExit):
            release.verify(self.version)
        os.environ["EXISTING_DIGEST"] = self.digest
        self.info["RepoDigests"] = []
        with self.assertRaises(SystemExit):
            release.verify(self.version)
        self.smoke.assert_not_called()
        self.promote.assert_not_called()
