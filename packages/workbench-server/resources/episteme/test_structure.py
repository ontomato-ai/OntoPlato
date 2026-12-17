"""Structure regressions run without Office or model dependencies."""
import importlib.util
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from unittest.mock import patch, MagicMock
from zipfile import ZipFile

spec = importlib.util.spec_from_file_location("episteme_parser", Path(__file__).with_name("parser.py"))
parser = importlib.util.module_from_spec(spec)
spec.loader.exec_module(parser)


class StructureTest(unittest.TestCase):
    def test_timed_out_conversion_kills_descendants_and_reports_timeout(self):
        process = MagicMock()
        process.pid = 12345
        process.communicate.side_effect = [subprocess.TimeoutExpired('office', 1), (b'', b'')]
        with patch.object(parser.subprocess, 'Popen') as popen, patch.object(parser.os, 'killpg') as kill:
            popen.return_value.__enter__.return_value = process
            with self.assertRaisesRegex(ValueError, '^PARSER_TIMEOUT: office$'):
                parser.run(['office'], timeout=1)
            kill.assert_called_once_with(12345, parser.signal.SIGKILL)
            self.assertEqual(process.communicate.call_count, 2)

    def test_office_conversion_has_its_own_bounded_budget(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(parser, 'run') as run:
            parser.office_pdf(Path(directory) / 'manual.docx', directory)
            self.assertEqual(run.call_args.kwargs['timeout'], 300)

    def test_real_command_timeout_is_distinct_from_invalid_content(self):
        with self.assertRaisesRegex(ValueError, '^PARSER_TIMEOUT:'):
            parser.run([sys.executable, '-c', 'import time; time.sleep(30)'], timeout=0.05)

    def test_html_table_preserves_empty_cells_and_ignores_scripts(self):
        html = parser.HTMLBlocks()
        html.feed('<h1>Roster</h1><table><tr><th>ID</th><th>Name</th></tr>'
                  '<tr><td>P-1</td><td></td></tr><tr><td>P-2</td><td>Alice</td></tr></table>'
                  '<script>hidden</script><p>After table</p>')
        html.flush()
        table = next(block for block in html.blocks if block['kind'] == 'table')
        self.assertEqual(table['structure']['headers'], ['ID', 'Name'])
        self.assertEqual(table['structure']['rows'], [['P-1', ''], ['P-2', 'Alice']])
        self.assertEqual(table['headingPath'], ['Roster'])
        self.assertNotIn('hidden', str(html.blocks))
        self.assertEqual(html.blocks[-1]['text'], 'After table')

    def test_spreadsheet_sparse_columns_and_original_row_positions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'sample.xlsx'
            with ZipFile(path, 'w') as archive:
                archive.writestr('xl/workbook.xml', '<workbook xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                    '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>')
                archive.writestr('xl/_rels/workbook.xml.rels', '<Relationships><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
                archive.writestr('xl/worksheets/sheet1.xml', '<worksheet><sheetData>'
                    '<row r="1"><c r="A1" t="inlineStr"><is><t>ID</t></is></c>'
                    '<c r="C1" t="inlineStr"><is><t>Value</t></is></c></row>'
                    '<row r="7"><c r="A7" t="inlineStr"><is><t>P-1</t></is></c>'
                    '<c r="C7"><v>42</v></c></row></sheetData></worksheet>')
            blocks, _ = parser.office(path, '.xlsx')
            self.assertEqual(blocks[0]['structure']['headers'], ['ID', '', 'Value'])
            self.assertEqual(blocks[0]['structure']['rows'], [['P-1', '', '42']])
            self.assertEqual(blocks[0]['structure']['rowLocations'][1]['row'], 7)


if __name__ == '__main__':
    unittest.main()
