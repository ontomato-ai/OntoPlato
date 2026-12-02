"""Enterprise deployment credential and Compose boundary checks, without starting images."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("prepare", ROOT / "deploy/prepare-env.py")
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)


class EnterpriseDeployment(unittest.TestCase):
    def test_prepare_generates_case_signing_key_once(self):
        with tempfile.TemporaryDirectory() as temp:
            env = Path(temp) / ".env"
            env.write_text("POSTGRES_PASSWORD=keep-pg\n")
            prepare.prepare(env)
            written = env.read_text()
            self.assertRegex(written, r"ONTOMATO_CASE_SIGNING_KEY=[A-Za-z0-9_-]{43}\n")
            prepare.prepare(env)
            self.assertEqual(env.read_text(), written)
            self.assertEqual(env.stat().st_mode & 0o777, 0o600)

    def test_datarag_and_praxis_receive_the_same_case_signing_key(self):
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp) / "deploy"
            project.mkdir()
            for name in ("docker-compose.yml", "docker-compose.registry.yml", "initdb.sql"):
                (project / name).write_bytes((ROOT / "deploy" / name).read_bytes())
            env = project / ".env"
            env.write_text(
                (ROOT / "deploy/.env.example").read_text()
                + "\nARCH=amd64\nPOSTGRES_PASSWORD=test-pg\nPUBLIC_HOST=127.0.0.1\n"
                + "ONTOMATO_MODEL_RUNTIME_TOKEN=test-model-key\nONTOMATO_VERSION=fixture-version\n"
                + "COMPOSE_PROFILES=praxis\n"
            )
            prepare.prepare(env)
            help_result = subprocess.run(
                ["docker", "compose", "config", "--help"],
                text=True,
                capture_output=True,
            )
            config_args = [
                "docker", "compose", "--project-directory", str(project),
                "--env-file", str(env),
                "-f", str(project / "docker-compose.yml"),
                "-f", str(project / "docker-compose.registry.yml"),
                "config",
            ]
            if "--no-env-resolution" in help_result.stdout:
                config_args.append("--no-env-resolution")
            config_args.extend(["--format", "json"])
            result = subprocess.run(
                config_args,
                text=True,
                capture_output=True,
                env={key: value for key, value in os.environ.items() if key != "ONTOMATO_CASE_SIGNING_KEY"},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            services = json.loads(result.stdout)["services"]
            key = services["datarag"]["environment"]["ONTOMATO_CASE_SIGNING_KEY"]
            self.assertTrue(key)
            self.assertEqual(key, services["praxis"]["environment"]["ONTOMATO_CASE_SIGNING_KEY"])


if __name__ == "__main__":
    unittest.main()
