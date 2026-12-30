import base64
import json
import unittest
from unittest.mock import MagicMock, patch

from app.dag_bootstrap import check_runtime, provision
from app.execution_plugin_package import MANIFEST, PACKAGE_ID, validate_package


class BootstrapTest(unittest.TestCase):
    @patch("app.dag_bootstrap.package_row", side_effect=[None, {"status": "enabled"}])
    def test_install_matches_upload_payload(self, _):
        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = None
        self.assertEqual(provision(conn), "enabled")
        self.assertIn("pg_advisory_xact_lock(73129410)", conn.execute.call_args_list[0].args[0])
        sql, (key, name, payload) = conn.execute.call_args.args
        self.assertIn("do nothing", sql)
        self.assertEqual((key, name), (PACKAGE_ID, MANIFEST["display_name"]))
        data = json.loads(payload)
        self.assertEqual(validate_package(base64.b64decode(data["archive"])), data["manifest"])

    def test_preserve_admin_decisions(self):
        for status in ("enabled", "disabled", "uninstalled"):
            with patch("app.dag_bootstrap.package_row", return_value={"status": status}):
                conn = MagicMock()
                self.assertEqual(provision(conn), status)
                conn.execute.assert_called_once_with("select pg_advisory_xact_lock(73129410)")

    @patch("app.dag_bootstrap.package_row", return_value=None)
    def test_active_tasks_block_install(self, _):
        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = (1,)
        with self.assertRaises(RuntimeError):
            provision(conn)

    @patch("app.dag_bootstrap.capabilities", return_value={lang: {"available": True, "compiler": True} for lang in MANIFEST["languages"]})
    def test_java_requires_compiler(self, capabilities):
        capabilities.return_value["java"]["compiler"] = False
        with self.assertRaisesRegex(RuntimeError, "java"):
            check_runtime()
