"""冻结事实、可选插件和真实三语言进程的关键边界回归。"""
import asyncio
from io import BytesIO
import json
from pathlib import Path
import shutil
import sys
import threading
from types import SimpleNamespace
import zipfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.execution_role import execution_role, runs_workers
from app.snapshot_contract import freeze_context, pinned_context, current_context, validate_bundle, compare_lineage
from app.script_runtime import build_script, execute_script, validate_script, validate_dag


def test_script_stdin_payload_keeps_inputs_at_top_level_and_nested():
    from app.dag_worker import script_stdin_payload

    payload = script_stdin_payload({"app_key": "key", "sign": "sig"}, {"step0": {"ok": True}})

    assert payload["app_key"] == "key"
    assert payload["sign"] == "sig"
    assert payload["inputs"] == {"app_key": "key", "sign": "sig"}
    assert payload["upstream"] == {"step0": {"ok": True}}
from app.script_templates import build_template, SOURCE_PYTHON, SOURCE_JAVASCRIPT, SOURCE_JAVA


def test_runtime_wait_requires_one_worker_with_all_languages_and_java_compiler():
    from app.execution_api import runtime_wait_status
    body = {"dag": {"scripts": {"a": {"manifest": {"language": "java"}},
                               "b": {"manifest": {"language": "python"}}}}}
    split = [{"capabilities": {"java": {"available": True, "compiler": True}}},
             {"capabilities": {"python": {"available": True}}}]
    assert runtime_wait_status("dag", body, split)["waiting_for_runtime"]
    combined = [{"capabilities": {"java": {"available": True, "compiler": False},
                                  "python": {"available": True}}}]
    assert runtime_wait_status("dag", body, combined)["waiting_for_runtime"]
    combined[0]["capabilities"]["java"]["compiler"] = True
    assert not runtime_wait_status("dag", body, combined)["waiting_for_runtime"]
    assert runtime_wait_status("build", {"language": "python"}, [])["waiting_for_runtime"]


def test_old_deployment_defaults_to_combined_and_api_does_not_consume(monkeypatch):
    monkeypatch.delenv("DATA_SYNC_SERVICE_ROLE", raising=False)
    assert execution_role() == "combined" and runs_workers()
    monkeypatch.setenv("DATA_SYNC_SERVICE_ROLE", "api")
    assert not runs_workers()
    monkeypatch.setenv("DATA_SYNC_SERVICE_ROLE", "typo")
    with pytest.raises(ValueError):
        execution_role()


def context(project=1):
    return {"project_id": project, "resources": {"publication_plan": {
        "sources": [{"id": 1}], "mapping": {}, "ontology": {}},
        "semantic_snapshot": {"assets": [{"asset_type": "term", "name": "术语"}]}}}


def test_frozen_context_cannot_drift_and_is_isolated_between_projects():
    original = context()
    bundle = freeze_context(1, original)
    original["resources"]["publication_plan"]["sources"].clear()
    with pinned_context(1, bundle):
        assert current_context(1)["resources"]["publication_plan"]["sources"]
        assert current_context(2) is None
        value = current_context(1)
        value.clear()
        assert current_context(1)
    assert current_context(1) is None
    with pytest.raises(ValueError, match="project"):
        validate_bundle(2, bundle)
    bundle["context"]["resources"]["semantic_snapshot"]["assets"].clear()
    with pytest.raises(ValueError, match="checksum"):
        validate_bundle(1, bundle)


def test_changed_lineage_requires_review():
    old = freeze_context(1, context())
    new_context = context()
    new_context["resources"]["publication_plan"]["mapping"] = {"new_rule": True}
    assert compare_lineage(old, freeze_context(1, new_context))["changed_sections"] == ["mapping"]


def test_data_revision_change_does_not_invalidate_script_but_schema_change_does():
    original = context()
    original["resources"]["publication_plan"]["sources"] = [
        {"scan_id": "s", "schema_fingerprint": "v1", "data_revision_id": 1}]
    old = freeze_context(1, original)
    scan = original["resources"]["publication_plan"]["sources"][0]
    scan["data_revision_id"] = 2
    assert not compare_lineage(old, freeze_context(1, original))["requires_review"]
    scan["schema_fingerprint"] = "v2"
    assert compare_lineage(old, freeze_context(1, original))["requires_review"]


def test_batch_markers_do_not_invalidate_scripts_but_target_labels_do():
    original = context()
    scan = {"scan_id": "s", "change_set_id": "a", "change_set_checksum": "a"}
    original["resources"]["publication_plan"]["sources"] = [scan]
    old = freeze_context(1, original)
    scan.update(change_set_id="b", change_set_checksum="b")
    assert not compare_lineage(old, freeze_context(1, original))["requires_review"]
    original["resources"]["publication_plan"]["ontology"]["desc"] = "改变产物内容"
    assert compare_lineage(old, freeze_context(1, original))["requires_review"]


@pytest.mark.parametrize("language,source", [
    ("python", 'import json,sys; print(json.dumps({"value": json.load(sys.stdin)["value"] + 1}))'),
    ("javascript", 'const fs=require("fs"); console.log(JSON.stringify({value:JSON.parse(fs.readFileSync(0,"utf8")).value+1}));'),
    ("java", 'public class Main { public static void main(String[] args) { System.out.println("java-ok"); } }'),
])
def test_real_script_build_and_execution(language, source):
    if language == "java" and not shutil.which("javac"):
        pytest.skip("JDK unavailable")
    if language == "javascript" and not shutil.which("node"):
        pytest.skip("Node unavailable")
    package = build_script(validate_script({"language": language, "source": source}))
    result = execute_script(package, {"value": 41})
    assert result["exit_code"] == 0
    assert "java-ok" in result["log"] if language == "java" else json.loads(result["log"])["value"] == 42
    package["manifest"]["source"] += "tampered"
    with pytest.raises(ValueError, match="校验和"):
        execute_script(package, {})


@pytest.mark.parametrize("language,source,entrypoint", [
    ("python", SOURCE_PYTHON, "Main"),
    ("javascript", SOURCE_JAVASCRIPT, "Main"),
    ("java", SOURCE_JAVA, "SourceRead"),
])
def test_source_helper_templates_compile(language, source, entrypoint):
    if language == "java" and not shutil.which("javac"):
        pytest.skip("JDK unavailable")
    if language == "javascript" and not shutil.which("node"):
        pytest.skip("Node unavailable")
    build_script(validate_script({"language": language, "source": source, "entrypoint": entrypoint}))


@pytest.mark.parametrize("language", ["python", "javascript", "java"])
def test_source_helper_sends_real_json_and_stable_cursor(language):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    if language == "java" and not shutil.which("javac"):
        pytest.skip("JDK unavailable")
    if language == "javascript" and not shutil.which("node"):
        pytest.skip("Node unavailable")
    requests = []
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers['Content-Length']))
            try:
                requests.append(json.loads(raw))
            except ValueError:
                self.send_response(400)
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"data":{"rows":[]}}')
        def log_message(self, *_args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    source, entrypoint = {
        'python': (SOURCE_PYTHON + '\nquery_source("scan", 7, 10, "key")', 'Main'),
        'javascript': (SOURCE_JAVASCRIPT + '\nquerySource("scan",7,10,"key").catch(e=>{console.error(e);process.exitCode=1;});', 'Main'),
        'java': (SOURCE_JAVA.rsplit('}', 1)[0] + '\npublic static void main(String[] args) throws Exception { querySource("scan",7,10,"key"); }\n}', 'SourceRead'),
    }[language]
    try:
        package = build_script(validate_script({'language': language, 'source': source, 'entrypoint': entrypoint}))
        result = execute_script(package, {}, source_access={'endpoint': 'http://127.0.0.1:' + str(server.server_port), 'grant': 'test-only'})
        assert result['exit_code'] == 0, result['log']
        assert requests == [{'scan_id': 'scan', 'after_row_index': 7, 'after_row_key': 'key', 'batch_size': 10}]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_script_times_out_and_does_not_inherit_service_secrets(monkeypatch):
    monkeypatch.setenv("DATA_SYNC_INTERNAL_TOKEN", "should-never-reach-script")
    package = build_script(validate_script({"language": "python", "source":
        'import os; assert "DATA_SYNC_INTERNAL_TOKEN" not in os.environ; print("isolated")'}))
    assert "isolated" in execute_script(package, {})["log"]
    package = build_script(validate_script({"language": "python", "timeout_seconds": 1,
        "source": "import time; time.sleep(5)"}))
    with pytest.raises(TimeoutError):
        execute_script(package, {})


def test_script_cooperative_cancel():
    stop = threading.Event()
    stop.set()
    package = build_script(validate_script({"language": "python", "source": "import time; time.sleep(5)"}))
    with pytest.raises(RuntimeError, match="取消"):
        execute_script(package, {}, cancel=stop)


def test_dag_unknown_dependency_and_cycle_rejected():
    scripts = {"s1": {}}
    nodes = [{"id": "a", "script_id": "s1", "depends_on": ["b"]}, {"id": "b", "script_id": "s1", "depends_on": ["a"]}]
    with pytest.raises(ValueError, match="循环"):
        validate_dag({"nodes": nodes}, scripts)
    nodes[1]["depends_on"] = []
    assert [n["id"] for n in validate_dag({"nodes": nodes}, scripts)] == ["b", "a"]


@pytest.mark.parametrize("language,filename", [("python", "main.py"), ("java", "Main.java"), ("javascript", "main.js")])
def test_database_templates_contain_transaction_crud_and_no_credentials(language, filename):
    plugin = SimpleNamespace(manifest={}, target_type="postgresql")
    with zipfile.ZipFile(BytesIO(build_template(plugin, language))) as archive:
        source = archive.read(filename).decode()
        for operation in ("SELECT", "INSERT", "UPDATE", "DELETE"):
            assert operation in source
        assert "DATAGOV_CONNECTION_" in source
        assert "rollback" in source.lower() or (language == "python" and "engine.begin()" in source)
        if language == "python":
            compile(source, filename, "exec")


def test_external_plugin_template_cannot_escape_root(tmp_path):
    plugin = SimpleNamespace(manifest={"script_templates": {"python": "../outside"}}, package_path=tmp_path)
    with pytest.raises(ValueError, match="目录"):
        build_template(plugin, "python")


def test_lineage_execution_does_not_require_model_publication_but_rejects_tampering():
    import hashlib
    from app.publication.contracts import validate_publication_plan, recompute_publication_plan_checksum
    plan = {"contract": "data-sync-plan/v1", "project_id": 1,
            "ontology": {"publish_namespace": "demo"}, "mapping": {"rules": []},
            "sources": [], "release_scope": {"scope_type": "full"}, "quality_policy": {}}
    facts = {k: plan[k] for k in ("project_id", "ontology", "mapping", "sources")}
    plan["lineage_binding"] = {"contract": "data-sync-lineage/v1", "checksum":
        hashlib.sha256(json.dumps(facts, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()}
    recompute_publication_plan_checksum(plan)
    assert validate_publication_plan(plan, require_published_candidate=True)["lineage_binding"]
    plan["ontology"]["publish_namespace"] = "tampered"
    with pytest.raises(ValueError, match="血缘"):
        validate_publication_plan(plan, require_published_candidate=True)


@pytest.mark.asyncio
async def test_api_lifecycle_does_not_recover_or_start_workers(monkeypatch):
    from app.lifecycle import build_lifespan
    monkeypatch.setenv("DATA_SYNC_SERVICE_ROLE", "api")
    called = []
    async def worker():
        called.append("worker")
    lifespan = build_lifespan(initialize=lambda: called.append("init"),
        recoveries=[lambda: called.append("recover")], worker_factories=lambda: [worker])
    async with lifespan(None):
        await asyncio.sleep(0)
    assert called == ["init"]
