"""Run with python -m unittest test_bootstrap in the matching worker image."""
import base64
import json
import unittest
from unittest.mock import MagicMock, patch

from app.execution_plugin_package import MANIFEST, PACKAGE_ID, validate_package
from bootstrap import check_runtime, provision


class BootstrapTest(unittest.TestCase):
    @patch("bootstrap.package_row", side_effect=[None, {"status": "enabled"}])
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
            conn = MagicMock()
            with patch("bootstrap.package_row", return_value={"status": status}):
                self.assertEqual(provision(conn), status)
                conn.execute.assert_called_once_with("select pg_advisory_xact_lock(73129410)")

    @patch("bootstrap.package_row", return_value=None)
    def test_active_tasks_block_install(self, _):
        with self.assertRaises(RuntimeError):
            provision(MagicMock())

    @patch("bootstrap.capabilities", return_value={lang: {"available": True} for lang in MANIFEST["languages"]})
    def test_java_requires_compiler(self, _):
        with self.assertRaisesRegex(RuntimeError, "java"):
            check_runtime()
