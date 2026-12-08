"""Structure regressions run without Office or model dependencies."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

spec = importlib.util.spec_from_file_location("episteme_parser", Path(__file__).with_name("parser.py"))
parser = importlib.util.module_from_spec(spec)
spec.loader.exec_module(parser)


class StructureTest(unittest.TestCase):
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
