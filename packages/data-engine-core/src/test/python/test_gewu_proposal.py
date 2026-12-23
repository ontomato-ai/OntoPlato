"""Exercise the exact deployed Python entries with synthetic proposal receipts."""
import contextlib
import io
import json
from pathlib import Path
import runpy
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2] / "main/resources/gewu"


def execute(entry, receipt, **parameters):
    runtime = types.ModuleType("query_runtime")
    runtime.parameters = {"proposal_json": json.dumps(receipt), **parameters}
    with tempfile.TemporaryDirectory() as folder:
        for src, dst in ((entry, "main"), ("proposal", "proposal")):
            Path(folder, dst + ".py").write_bytes((ROOT / (src + ".py")).read_bytes())
        buf = io.StringIO()
        with patch.dict(sys.modules, query_runtime=runtime), patch.object(sys, "path", [folder] + sys.path):
            with contextlib.redirect_stdout(buf):
                runpy.run_path(str(Path(folder, "main.py")))
        return json.loads(buf.getvalue())["answer"]


class GewuProposalTest(unittest.TestCase):
    def setUp(self):
        self.receipt = {"success": True, "project_id": 100, "ontology_id": 23, "datasource_id": 10,
                        "entities": [{"table_name": name, "class_name": name.title(),
                                      "source_refs": [{"datasource_id": 10, "table_name": name}],
                                      "primary_keys": ["tenant", "code"],
                                      "attributes": [{"name_en": field, "mapping_type": "direct",
                                                      "is_identity": field != "remark", "governance_type": "varchar",
                                                      "existing_attr_key": "customer_no" if field == "code" else ""}
                                                     for field in ("tenant", "code", "remark")]}
                                     for name in ("customer", "buyer")]}

    def test_read(self):
        rows = execute("inspect", self.receipt)
        self.assertEqual([(x["table_name"], x["identity_count"], x["attribute_count"], x["existing_count"])
                          for x in rows], [("customer", 2, 3, 1), ("buyer", 2, 3, 1)])

    def test_prepare_idempotent_no_save(self):
        result = execute("prepare", self.receipt, table_name="customer")
        self.assertEqual(result, execute("prepare", self.receipt, table_name="customer"))
        self.assertFalse(result["saved"])
        obj, = result["payload"]["objects"]
        self.assertEqual(obj["identity_columns"], ["tenant", "code"])
        attr = obj["attributes"][1]
        self.assertEqual(attr["name_en"], "customer_no")
        self.assertEqual(attr["source_field_refs"]["field_name"], "code")
        self.assertEqual(attr["source_field_refs"]["table_name"], "customer")

    def test_refuse_unknown_and_wrong_source(self):
        with self.assertRaises(ValueError):
            execute("prepare", self.receipt, table_name="other")
        self.receipt["entities"][0]["source_refs"][0]["datasource_id"] = 20
        with self.assertRaises(ValueError):
            execute("inspect", self.receipt)

    def test_refuse_duplicate(self):
        self.receipt["entities"] *= 2
        with self.assertRaises(ValueError):
            execute("prepare", self.receipt, table_name="customer")


if __name__ == "__main__":
    unittest.main()
