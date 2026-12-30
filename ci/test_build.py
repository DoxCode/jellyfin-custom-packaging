import os
import runpy
import sys
import unittest
from unittest.mock import patch, Mock

import yaml


class BuildTests(unittest.TestCase):
    @patch.dict(os.environ, DOXCODE_BUILD="1", CUSTOM_VERSION="12.4-custom.1.1")
    @patch.object(sys, "argv", ["build.py", "v12.4", "docker", "amd64", "--local"])
    @patch("platform.machine", return_value="x86_64")
    @patch("os.system", return_value=0)
    @patch("git.Repo")
    def test_native_build(self, repo, system, _machine):
        with open("build.yaml", encoding="utf-8") as file:
            frameworks = yaml.safe_load(file)["frameworks"]
        modules = []
        for name, args in frameworks.items():
            module = Mock()
            module.name = name
            module.module.return_value.commit.side_effect = lambda sha: sha
            module.module.return_value.iter_commits.return_value = list(next(iter(args.values())))
            module.module.return_value.head.commit.hexsha = "a" * 40
            modules.append(module)
        repo.return_value.submodules = modules
        repo.return_value.head.commit.hexsha = "b" * 40

        runpy.run_path("build.py")
        system.assert_called_once()
        command = system.call_args.args[0]
        self.assertIn("docker buildx build", command)
        self.assertIn("--load", command)
        self.assertIn("--iidfile out/image.id", command)
        self.assertIn("DOTNET_VERSION=10.0", command)
        self.assertIn("NODEJS_VERSION=24", command)
        self.assertIn("org.opencontainers.image.version=12.4-custom.1.1", command)
        self.assertIn("org.opencontainers.image.revision=" + "b" * 40, command)
        self.assertNotIn("--push", command)

        system.reset_mock()
        modules[0].module.return_value.iter_commits.return_value = []
        with self.assertRaises(SystemExit):
            runpy.run_path("build.py")
        system.assert_not_called()
