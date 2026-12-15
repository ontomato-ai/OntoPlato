import json
import io
import zipfile

import pytest

from app.targets.registry import build_target_plugin_registry
from app.targets.package_service import TargetPluginPackageService


def test_registry_exposes_mysql_and_postgresql_target_plugins():
    registry = build_target_plugin_registry()

    mysql = registry.get("mysql")
    postgresql = registry.get("postgresql")

    assert mysql is not None
    assert postgresql is not None
    assert mysql.manifest["target_type"] == "mysql"
    assert postgresql.manifest["target_type"] == "postgresql"
    assert "target_sink" in mysql.manifest["extension_points"]
    assert "target_sink" in postgresql.manifest["extension_points"]


def test_disabled_target_plugin_is_not_publishable():
    registry = build_target_plugin_registry(state={"mysql": {"enabled": False}})

    assert registry.publishable("mysql") is False
    assert "停用" in registry.unavailable_reason("mysql")


def test_public_manifest_contains_driver_and_form_metadata():
    registry = build_target_plugin_registry()

    payload = registry.list_public()
    by_type = {item["target_type"]: item for item in payload}

    assert by_type["mysql"]["driver"]["package"] == "PyMySQL"
    assert by_type["postgresql"]["driver"]["package"] == "psycopg"
    assert by_type["mysql"]["config_schema"]["database"]["required"] is True
    assert by_type["postgresql"]["capabilities"]["foreign_keys"] is True
    assert by_type["mysql"]["capabilities"]["max_parallelism"] == 1
    assert by_type["postgresql"]["capabilities"]["max_parallelism"] == 1


def test_registry_loads_builtin_and_external_plugin_roots(tmp_path):
    external_root = tmp_path / "external"
    plugin_dir = external_root / "customer_sql"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "plugin.json").write_text(
        json.dumps(
            {
                "name": "customer.sql_target",
                "version": "1.0.0",
                "display_name": "客户 SQL 目标",
                "extension_points": ["target_sink"],
                "target_type": "customer_sql",
                "target_label": "客户 SQL",
                "target_category": "database",
                "factory": "customer_sql.sink:build_sink",
                "connection_test": "customer_sql.driver:test_connection",
                "driver": {"package": "json", "module": "json"},
                "config_schema": {},
                "capabilities": {"incremental": True},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    registry = build_target_plugin_registry(roots=[external_root])

    assert registry.get("customer_sql") is not None
    assert registry.is_database_target("customer_sql") is True
    assert registry.publishable("customer_sql") is True


def test_registry_reload_preserves_runtime_state(tmp_path):
    plugin_dir = tmp_path / "custom"
    plugin_dir.mkdir(parents=True)
    manifest = {
        "name": "customer.custom",
        "version": "1.0.0",
        "extension_points": ["target_sink"],
        "target_type": "custom",
        "target_category": "database",
        "factory": "custom.sink:build_sink",
        "connection_test": "custom.driver:test_connection",
        "driver": {"package": "json", "module": "json"},
    }
    (plugin_dir / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    registry = build_target_plugin_registry(roots=[tmp_path])
    registry.set_enabled("custom", False)

    registry.reload(roots=[tmp_path])

    assert registry.get("custom") is not None
    assert registry.get("custom").state_enabled is False


def test_target_plugin_package_installs_only_package_owned_symbols(tmp_path):
    buffer = io.BytesIO()
    manifest = {
        "name": "customer.custom",
        "version": "1.0.0",
        "extension_points": ["target_sink"],
        "target_type": "custom",
        "target_category": "database",
        "factory": "custom.sink:build_sink",
        "connection_test": "custom.driver:test_connection",
        "driver": {"package": "json", "module": "json"},
    }
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("custom/plugin.json", json.dumps(manifest))
        archive.writestr("custom/__init__.py", "")
        archive.writestr("custom/sink.py", "def build_sink(target, **kwargs): return object()\n")
        archive.writestr("custom/driver.py", "def test_connection(target): return {'status': 'success'}\n")

    service = TargetPluginPackageService(tmp_path / "external")
    installed = service.install_package("custom.zip", buffer.getvalue())

    assert installed["target_type"] == "custom"
    assert (tmp_path / "external" / "custom" / "plugin.json").exists()

    next_manifest = {**manifest, "version": "2.0.0"}
    next_buffer = io.BytesIO()
    with zipfile.ZipFile(next_buffer, "w") as archive:
        archive.writestr("custom/plugin.json", json.dumps(next_manifest))
        archive.writestr("custom/__init__.py", "")
        archive.writestr("custom/sink.py", "def build_sink(target, **kwargs): return object()\n")
        archive.writestr("custom/driver.py", "def test_connection(target): return {'status': 'success'}\n")

    service.install_package(
        "custom-2.0.0.zip",
        next_buffer.getvalue(),
        expected_target_type="custom",
    )
    group = service.list_package_groups()[0]
    assert group["active_version"] == "2.0.0"
    assert {item["version"] for item in group["versions"]} == {"1.0.0", "2.0.0"}
    assert service.download_version("custom", "1.0.0")["content"] == buffer.getvalue()

    service.activate_version("custom", "1.0.0")
    service.delete_version("custom", "2.0.0")
    assert [item["version"] for item in service.list_package_groups()[0]["versions"]] == ["1.0.0"]

    manifest["factory"] = "app.targets.m3.sink:build_sink"
    bad = io.BytesIO()
    with zipfile.ZipFile(bad, "w") as archive:
        archive.writestr("custom/plugin.json", json.dumps(manifest))
        archive.writestr("custom/__init__.py", "")
    with pytest.raises(ValueError, match="必须位于插件包"):
        service.install_package("bad.zip", bad.getvalue())


def test_registry_rejects_incomplete_target_sink(tmp_path):
    plugin_dir = tmp_path / "broken"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "plugin.json").write_text(
        json.dumps({
            "name": "customer.broken",
            "version": "1.0.0",
            "extension_points": ["target_sink"],
            "target_type": "broken",
            "target_category": "database",
            "factory": "broken.sink:build_sink",
            "connection_test": "broken.driver:test_connection",
            "driver": {"package": "json", "module": "json"},
        }),
        encoding="utf-8",
    )
    (plugin_dir / "__init__.py").write_text("", encoding="utf-8")
    (plugin_dir / "sink.py").write_text("def build_sink(target, **kwargs): return object()\n", encoding="utf-8")
    (plugin_dir / "driver.py").write_text("def test_connection(target): return {'status': 'success'}\n", encoding="utf-8")
    registry = build_target_plugin_registry(roots=[tmp_path])

    with pytest.raises(RuntimeError, match="未完整实现 TargetSink"):
        registry.build_sink({"target_type": "broken"})
