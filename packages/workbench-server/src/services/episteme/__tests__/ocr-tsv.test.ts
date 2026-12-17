import { execFile } from "node:child_process";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import { it } from "vitest";

it("preserves literal OCR quotes without absorbing subsequent TSV rows into document text", async () => {
  const parser = fileURLToPath(new URL("../../../../resources/episteme/parser.py", import.meta.url));
  await promisify(execFile)(process.env.EPISTEME_PYTHON ?? "python3", ["-c", String.raw`
import importlib.util
import sys
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("parser", sys.argv[1])
parser = importlib.util.module_from_spec(spec)
spec.loader.exec_module(parser)
header = "level page_num block_num par_num line_num word_num left top width height conf text".split()
def row(block, text):
    return "\t".join(["5", "1", str(block), "1", "1", "1", "10", str(block * 30), "80", "20", "95", text])
tsv = "\t".join(header) + "\n" + "\n".join([row(1, '"Pending'), row(2, 'approval"'), row(3, "R-001")]) + "\n"
with patch.object(parser, "run", return_value=tsv.encode()):
    blocks = parser.ocr("scan.png")
assert [block["text"] for block in blocks] == ['"Pending', 'approval"', "R-001"], blocks
assert all("\t" not in block["text"] for block in blocks)
`, parser]);
});
