"""真实 PostgreSQL 上执行三语言模板；驱动依赖由测试环境显式提供。"""
import os
from pathlib import Path
import sys

import psycopg
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.script_runtime import validate_script, build_script, execute_script
from app.script_templates import PYTHON, JAVA, JAVASCRIPT

URL = os.environ.get("TEST_EXECUTION_DATABASE_URL")


@pytest.mark.parametrize("language,source", [("python", PYTHON), ("java", JAVA), ("javascript", JAVASCRIPT)])
def test_template_crud_against_test_postgresql(language, source):
    if not URL:
        pytest.skip("需要独立测试数据库")
    if language == "java" and not os.environ.get("SCRIPT_JAVA_DEPENDENCIES"):
        pytest.skip("需要离线 JDBC 依赖目录")
    if language == "javascript" and not os.environ.get("SCRIPT_NODE_MODULES"):
        pytest.skip("需要离线 Node 依赖目录")
    config = psycopg.conninfo.conninfo_to_dict(URL)
    package = build_script(validate_script({"language": language, "source": source, "target_ids": [1]}))
    result = execute_script(package, {}, connections={"1": {"target_type": "postgresql",
        "config": {"host": config.get("host"), "port": int(config.get("port", 5432)), "database": config.get("dbname")},
        "auth_config": {"username": config.get("user"), "password": config.get("password", "")}}})
    assert result["exit_code"] == 0
    with psycopg.connect(URL) as conn:
        assert conn.execute("select count(*) from sync_example where id=900001").fetchone()[0] == 0
