"""Deployment credential and Compose boundary checks, without starting images."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib.util
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("prepare", ROOT / "deploy/prepare-env.py")
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)


class RuntimeDeployment(unittest.TestCase):
    def test_upgrade_generates_once_preserves_old_secrets_and_rejects_duplicate(self):
        with tempfile.TemporaryDirectory() as temp:
            env = Path(temp) / ".env"
            original = "POSTGRES_PASSWORD=keep-pg\nONTOMATO_MODEL_RUNTIME_TOKEN=keep-model\n"
            env.write_text(original)
            prepare.prepare(env)
            written = env.read_text()
            self.assertTrue(written.startswith(original))
            self.assertRegex(written, r"AGENT_RUNTIME_SERVICE_TOKEN=[A-Za-z0-9_-]{43}\n")
            self.assertRegex(written, r"ONTOMATO_CASE_SIGNING_KEY=[A-Za-z0-9_-]{43}\n")
            self.assertRegex(written, r"PRAXIS_ADMIN_TOKEN=[A-Za-z0-9_-]{43}\n")
            self.assertRegex(written, r"PRAXIS_SECRET_KEY=[A-Za-z0-9_-]{43}\n")
            self.assertRegex(written, r"SA_TOKEN_JWT_SECRET=[A-Za-z0-9_-]{43}\n")
            self.assertRegex(written, r"ONTOMATO_AUTH_SALT=[A-Za-z0-9_-]{43}\n")
            for key in (
                "DATAGOV_ASSERTION_SECRET",
                "DATAGOV_SECRET_KEY",
                "DATAGOV_ENCRYPTION_KEY",
                "DATAGOV_SYNC_INTERNAL_TOKEN",
                "DATAGOV_MODEL_INFERENCE_TOKEN",
            ):
                self.assertRegex(written, rf"{key}=[A-Za-z0-9_-]{{43}}\n")
            self.assertNotIn("ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD=", written)
            if os.name == "posix":
                self.assertEqual(env.stat().st_mode & 0o777, 0o600)
            prepare.prepare(env)
            self.assertEqual(env.read_text(), written)
            # Explicitly provided ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD is preserved untouched.
            with_super_admin = written + "ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD=operator-chosen-pass\n"
            env.write_text(with_super_admin)
            prepare.prepare(env)
            self.assertEqual(env.read_text(), with_super_admin)
            env.write_text(written + "AGENT_RUNTIME_SERVICE_TOKEN=duplicate\n")
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                prepare.prepare(env)

    def test_auth_salt_file_imports_from_env_or_raw_file_and_rejects_conflict(self):
        with tempfile.TemporaryDirectory() as temp:
            env = Path(temp) / ".env"
            env.write_text("POSTGRES_PASSWORD=keep-pg\n")
            salt_env = Path(temp) / "legacy-salt.env"
            salt_env.write_text("# private salt\nONTOMATO_AUTH_SALT=fixture-legacy-salt-1\n")
            prepare.prepare(env, auth_salt_file=salt_env)
            written = env.read_text()
            self.assertIn("ONTOMATO_AUTH_SALT=fixture-legacy-salt-1\n", written)
            self.assertRegex(written, r"SA_TOKEN_JWT_SECRET=[A-Za-z0-9_-]{43}\n")
            if os.name == "posix":
                self.assertEqual(env.stat().st_mode & 0o777, 0o600)
            # Re-importing the exact same salt via raw single-line file is idempotent.
            raw_same = Path(temp) / "raw-same.txt"
            raw_same.write_text("fixture-legacy-salt-1\n")
            prepare.prepare(env, auth_salt_file=raw_same)
            self.assertEqual(env.read_text(), written)
            # A conflicting salt file is rejected without echoing the salt value.
            raw_conflict = Path(temp) / "raw-conflict.txt"
            raw_conflict.write_text("different-fixture-salt\n")
            with self.assertRaises(ValueError) as ctx:
                prepare.prepare(env, auth_salt_file=raw_conflict)
            self.assertIn("does not match --auth-salt-file", str(ctx.exception))
            self.assertNotIn("fixture-legacy-salt-1", str(ctx.exception))
            self.assertNotIn("different-fixture-salt", str(ctx.exception))

    def _render_compose(self, extra_env="", overlay_files=("docker-compose.registry.yml",), resolve_env_file=False):
        with tempfile.TemporaryDirectory() as temp:
            # Compose reads the service-level `env_file: .env` relative to the project
            # directory, not the --env-file override, so the project has to own the
            # prepared file. Copying the templates keeps this test off any local
            # deploy/.env that a checkout does not contain.
            project = Path(temp) / "deploy"
            project.mkdir()
            for name in ("docker-compose.yml", "docker-compose.registry.yml", "docker-compose.datagov.yml", "docker-compose.autoupdate.yml", "initdb.sh"):
                (project / name).write_bytes((ROOT / "deploy" / name).read_bytes())
            env = project / ".env"
            env.write_text(
                (ROOT / "deploy/.env.example").read_text()
                + "\nARCH=amd64\nPOSTGRES_PASSWORD=test-pg\nPUBLIC_HOST=127.0.0.1\n"
                + "ONTOMATO_MODEL_RUNTIME_TOKEN=test-model-key\nONTOMATO_VERSION=fixture-version\n"
                + "COMPOSE_PROFILES=praxis\n"
                + extra_env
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
            ]
            for overlay in overlay_files:
                config_args.extend(["-f", str(project / overlay)])
            config_args.append("config")
            if not resolve_env_file and "--no-env-resolution" in help_result.stdout:
                config_args.append("--no-env-resolution")
            config_args.extend(["--format", "json"])
            strip_keys = {
                "AGENT_RUNTIME_SERVICE_TOKEN",
                "ONTOMATO_CASE_SIGNING_KEY",
                "COMPOSE_PROJECT_NAME",
                "POSTGRES_USER",
                "POSTGRES_DB",
                "DATA_ENGINE_DB",
                "AGENT_RUNTIME_DATABASE",
                "ONTOMATO_LOG_DIR",
            }
            filtered_env = {
                key: value
                for key, value in os.environ.items()
                if key not in strip_keys
            }
            result = subprocess.run(
                config_args,
                text=True,
                capture_output=True,
                env=filtered_env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

    def test_compose_templates_share_credentials_and_isolate_runtime_storage(self):
        rendered = self._render_compose(overlay_files=("docker-compose.registry.yml", "docker-compose.autoupdate.yml"))
        self.assertEqual(rendered["name"], "ontoplato")
        self.assertIn("ontoplato-network", rendered["networks"])
        self.assertNotIn("data-agent-network", rendered["networks"])
        self.assertIn("postgres18_data", rendered["volumes"])

        services = rendered["services"]
        self.assertNotIn("data-agent", services)
        self.assertNotIn("datarag", services)
        for name, service in services.items():
            self.assertNotIn("container_name", service, f"service {name} must not hardcode container_name")

        postgres = services["postgres"]
        self.assertEqual(postgres["environment"]["POSTGRES_USER"], "ontoplato")
        self.assertEqual(postgres["environment"]["POSTGRES_DB"], "ontoplato")
        self.assertEqual(postgres["environment"]["DATA_ENGINE_DB"], "ontoplato_engine")
        self.assertTrue(
            any(v["target"] == "/docker-entrypoint-initdb.d/create-databases.sh" for v in postgres["volumes"])
        )

        workbench = services["workbench"]
        data_engine = services["data-engine"]
        runtime = services["agent-runtime"]
        praxis = services["praxis"]
        gateway = services["gateway"]

        settings = runtime["environment"]
        hosts = json.loads(settings["AGENT_RUNTIME_HOSTS"])
        self.assertEqual(hosts[0]["token"], workbench["environment"]["AGENT_RUNTIME_SERVICE_TOKEN"])
        hosts_by_id = {host["id"]: host for host in hosts}
        self.assertIs(hosts_by_id["workbench"].get("enginePlugins"), True)
        self.assertNotIn("enginePlugins", hosts_by_id["ontology"])
        for host in hosts:
            self.assertEqual(host["providers"], ["platform"])
            self.assertEqual(host["publishProviders"], ["platform"])
        self.assertEqual(data_engine["environment"]["ONTOMATO_SKILLS_DIR"], "/app/skills")
        self.assertEqual(data_engine["environment"]["DATA_ENGINE_DB"], "ontoplato_engine")
        self.assertEqual(data_engine["environment"]["POSTGRES_USER"], "ontoplato")
        self.assertEqual(data_engine["environment"]["POSTGRES_DB"], "ontoplato")
        self.assertEqual(data_engine["environment"]["WORKBENCH_INTERNAL_URL"], "http://workbench:3000")
        self.assertEqual(data_engine["environment"]["ONTOMATO_QUERY_CALLBACK_URL"], "http://data-engine:18087")
        self.assertEqual(data_engine["environment"]["NODE_ID"], "data-engine")
        self.assertEqual(workbench["environment"]["ONTOMATO_SKILLS_DIR"], "/app/skills")
        self.assertEqual(workbench["environment"]["DATA_QUERY_BASE_URL"], "http://data-engine:18087")
        self.assertEqual(workbench["environment"]["AGENT_RUNTIME_CALLBACK_URL"], "http://workbench:3000")
        self.assertEqual(workbench["environment"]["POSTGRES_USER"], "ontoplato")
        self.assertEqual(workbench["environment"]["POSTGRES_DB"], "ontoplato")
        self.assertEqual(settings["AGENT_RUNTIME_DATABASE"], "ontoplato")
        self.assertEqual(settings["AGENT_RUNTIME_SCHEMA"], "agent_runtime")
        self.assertEqual(settings["POSTGRES_USER"], "ontoplato")
        self.assertEqual(settings["POSTGRES_DB"], "ontoplato")
        self.assertNotIn("ports", runtime)
        self.assertEqual(runtime["volumes"][0]["target"], "/data")
        self.assertIn("/ontoplato-agent-runtime:", runtime["image"])
        self.assertIn("agent-runtime", workbench["depends_on"])
        self.assertIn("data-engine", workbench["depends_on"])
        case_signing_key = data_engine["environment"]["ONTOMATO_CASE_SIGNING_KEY"]
        self.assertTrue(case_signing_key)
        self.assertEqual(case_signing_key, praxis["environment"]["ONTOMATO_CASE_SIGNING_KEY"])
        self.assertEqual(praxis["environment"]["POSTGRES_USER"], "ontoplato")
        self.assertEqual(praxis["environment"]["POSTGRES_DB"], "ontoplato")
        self.assertEqual(gateway["environment"]["WORKBENCH_UPSTREAM"], "workbench:3000")
        self.assertEqual(gateway["environment"]["JAVA_UPSTREAM"], "data-engine:18087")
        self.assertEqual(gateway["environment"]["LEGACY_API_PREFIX"], "data-agent")
        self.assertEqual(services["watchtower"]["environment"]["WATCHTOWER_SCOPE"], "ontoplato")

    def test_compose_templates_propagate_custom_deployment_and_database_names(self):
        rendered = self._render_compose(
            extra_env=(
                "COMPOSE_PROJECT_NAME=legacy-site\n"
                "POSTGRES_USER=legacy_user\n"
                "POSTGRES_DB=legacy_platform\n"
                "DATA_ENGINE_DB=legacy_engine\n"
                "ONTOMATO_LOG_DIR=/var/log/ontoplato\n"
            ),
            overlay_files=("docker-compose.registry.yml", "docker-compose.autoupdate.yml"),
            resolve_env_file=True,
        )
        self.assertEqual(rendered["name"], "legacy-site")
        services = rendered["services"]
        for name in ("postgres", "data-engine", "agent-runtime", "workbench", "praxis"):
            self.assertEqual(services[name]["environment"]["POSTGRES_USER"], "legacy_user", name)
            self.assertEqual(services[name]["environment"]["POSTGRES_DB"], "legacy_platform", name)
        self.assertEqual(services["postgres"]["environment"]["DATA_ENGINE_DB"], "legacy_engine")
        self.assertEqual(services["data-engine"]["environment"]["DATA_ENGINE_DB"], "legacy_engine")
        self.assertEqual(services["agent-runtime"]["environment"]["AGENT_RUNTIME_DATABASE"], "legacy_platform")
        self.assertEqual(services["workbench"]["environment"]["ONTOMATO_LOG_DIR"], "/var/log/ontoplato")
        self.assertEqual(services["watchtower"]["environment"]["WATCHTOWER_SCOPE"], "legacy-site")

    def test_datagov_overlay_derives_internal_urls_and_shares_generated_secrets(self):
        rendered = self._render_compose(
            overlay_files=("docker-compose.registry.yml", "docker-compose.datagov.yml"),
        )
        services = rendered["services"]
        workbench = services["workbench"]["environment"]
        backend = services["datagov-backend"]["environment"]
        worker = services["datagov-worker"]["environment"]
        sync_api = services["datagov-sync-api"]["environment"]
        self.assertEqual(workbench["DATAGOV_API_URL"], "http://datagov-backend:8080")
        self.assertEqual(
            workbench["DATA_ENGINE_DATABASE_URL"],
            "postgresql://ontoplato:test-pg@postgres:5432/ontoplato_engine",
        )
        self.assertEqual(workbench["DATAGOV_ASSERTION_SECRET"], backend["PLATFORM_ASSERTION_SECRET"])
        self.assertEqual(worker["PLATFORM_ASSERTION_SECRET"], backend["PLATFORM_ASSERTION_SECRET"])
        self.assertEqual(backend["DATA_SYNC_INTERNAL_TOKEN"], sync_api["DATA_SYNC_INTERNAL_TOKEN"])
        for service in ("datagov-backend", "datagov-worker", "datagov-sync-api", "datagov-sync-worker"):
            self.assertIn(service, services)
            self.assertNotIn("ports", services[service], service)
        self.assertTrue(backend["SECRET_KEY"])
        self.assertTrue(backend["ENCRYPTION_KEY"])
        self.assertEqual(
            services["agent-runtime"]["environment"]["AGENT_RUNTIME_MODEL_INFERENCE_TOKEN"],
            backend["PLATFORM_MODEL_RUNTIME_TOKEN"],
        )

    def test_workbench_healthcheck_and_gateway_readiness_dependency(self):
        rendered = self._render_compose(overlay_files=("docker-compose.registry.yml", "docker-compose.autoupdate.yml"))
        services = rendered["services"]
        workbench = services["workbench"]
        gateway = services["gateway"]

        healthcheck = workbench.get("healthcheck")
        self.assertIsNotNone(healthcheck, "workbench must declare a readiness healthcheck")
        test_cmd = healthcheck["test"]
        self.assertEqual(test_cmd[:3], ["CMD", "node", "-e"])
        self.assertIn("http://127.0.0.1:3000/api/health", test_cmd[3])

        def duration_seconds(value):
            if isinstance(value, (int, float)):
                return value / 1_000_000_000
            parts = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", str(value))
            self.assertIsNotNone(parts, f"unexpected compose duration format: {value!r}")
            hours, minutes, seconds = (int(group or 0) for group in parts.groups())
            return hours * 3600 + minutes * 60 + seconds

        self.assertEqual(duration_seconds(healthcheck["interval"]), 5)
        self.assertEqual(duration_seconds(healthcheck["timeout"]), 5)
        self.assertEqual(healthcheck["retries"], 12)
        self.assertEqual(duration_seconds(healthcheck["start_period"]), 60)

        self.assertEqual(gateway["depends_on"]["workbench"]["condition"], "service_healthy")
        self.assertEqual(gateway["depends_on"]["data-engine"]["condition"], "service_healthy")

        # Verify every service_healthy dependency points to a service with a healthcheck
        # and the service dependency graph is acyclic so cold starts cannot deadlock.
        visiting, visited = set(), set()

        def walk(name):
            if name in visited:
                return
            self.assertNotIn(name, visiting, f"cycle in depends_on involving {name}")
            visiting.add(name)
            for dep, cfg in (services[name].get("depends_on") or {}).items():
                self.assertIn(dep, services)
                if isinstance(cfg, dict) and cfg.get("condition") == "service_healthy":
                    self.assertIn("healthcheck", services[dep], f"{name} waits on {dep} healthcheck")
                walk(dep)
            visiting.remove(name)
            visited.add(name)

        for service_name in services:
            walk(service_name)

        # Exercise the exact healthcheck script against a local HTTP server.
        probe_script = test_cmd[3]
        state = {"status": 200, "body": b"", "content_type": "application/json"}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != "/api/health":
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(state["status"])
                self.send_header("Content-Type", state["content_type"])
                self.end_headers()
                self.wfile.write(state["body"])

            def log_message(self, format, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            run_probe = lambda p: subprocess.run(
                ["node", "-e", probe_script.replace("127.0.0.1:3000", f"127.0.0.1:{p}")],
                capture_output=True,
                text=True,
                timeout=10,
            )

            state.update(
                status=200,
                content_type="application/json",
                body=json.dumps({"status": "ok", "timestamp": "2026-12-03T00:00:00.000Z", "build": {"version": "5.0.0", "sources": []}}).encode(),
            )
            self.assertEqual(run_probe(port).returncode, 0)

            for label, status, content_type, body in (
                ("http-502", 502, "text/html", b"<html>Bad Gateway</html>"),
                ("not-ok-status", 200, "application/json", json.dumps({"status": "starting", "build": {"version": "5.0.0"}}).encode()),
                ("missing-version", 200, "application/json", json.dumps({"status": "ok", "build": {"version": ""}}).encode()),
                ("invalid-json", 200, "text/plain", b"not-json"),
            ):
                with self.subTest(case=label):
                    state.update(status=status, content_type=content_type, body=body)
                    self.assertNotEqual(run_probe(port).returncode, 0)
        finally:
            server.shutdown()
            server.server_close()

        # Closed port must fail immediately rather than hanging or passing.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as closed:
            closed.bind(("127.0.0.1", 0))
            closed_port = closed.getsockname()[1]
        self.assertNotEqual(run_probe(closed_port).returncode, 0)


if __name__ == "__main__":
    unittest.main()
