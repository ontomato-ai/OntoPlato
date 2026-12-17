import { execFile } from "node:child_process";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import { it } from "vitest";

it("locates a long document without a quadratic paragraph comparison", async () => {
  const parser = fileURLToPath(new URL("../../../../resources/episteme/parser.py", import.meta.url));
  await promisify(execFile)(process.env.EPISTEME_PYTHON ?? "python3", ["-c", String.raw`
import importlib.util
import sys
spec = importlib.util.spec_from_file_location("parser", sys.argv[1])
parser = importlib.util.module_from_spec(spec)
spec.loader.exec_module(parser)
texts = [f"Section {i}: inspect calibration equipment before every maintenance operation." for i in range(1200)]
blocks = [parser.block(text, {"kind": "source", "path": f"word/body/{i}"}) for i, text in enumerate(texts)]
rendered = [parser.block(text, {"kind": "pdf", "page": i + 1, "bbox": [1, 2, 3, 4], "unit": "point"}) for i, text in enumerate(texts)]
parser.attach_layout(blocks, rendered)
assert all(block["location"]["page"] == i + 1 for i, block in enumerate(blocks))
assert [block["text"] for block in blocks] == texts
fuzzy = [parser.block("Inspect the pump weekly.", {"kind": "source", "path": "word/body/1"})]
parser.attach_layout(fuzzy, [parser.block("Inspect the pump weekly", {"page": 2, "bbox": [1, 2, 3, 4], "unit": "point"})])
assert fuzzy[0]["location"]["page"] == 2
`, parser], { timeout: 5000 });
});

it("OCRs repeated image content once while preserving every page occurrence", async () => {
  const parser = fileURLToPath(new URL("../../../../resources/episteme/parser.py", import.meta.url));
  await promisify(execFile)(process.env.EPISTEME_PYTHON ?? "python3", ["-c", String.raw`
import importlib.util, sys, tempfile
from pathlib import Path
spec = importlib.util.spec_from_file_location("parser", sys.argv[1])
parser = importlib.util.module_from_spec(spec)
spec.loader.exec_module(parser)
with tempfile.TemporaryDirectory() as directory:
    files = [Path(directory) / ("layout-" + str(i) + ".png") for i in range(3)]
    for i, file in enumerate(files):
        file.write_bytes(b"\x89PNG\r\n\x1a\n" + (b"same" if i < 2 else b"different"))
    xml = '<pdf2xml><page number="1">' + ''.join('<image left="0" top="0" width="100" height="50" src="' + str(p) + '"/>' for p in files) + '</page></pdf2xml>'
    parser.run = lambda *args, **kwargs: xml.encode()
    calls = []
    def ocr(source):
        calls.append(source.read_bytes())
        return [{"text": "recognized"}]
    parser.ocr = ocr
    result = parser.pdf_images(Path(directory) / 'source.pdf', directory, {1})
    assert len(calls) == 2
    assert len(result[1]) == 3
    assert all(item["text"] == "recognized" for item in result[1])
`, parser], { timeout: 5000 });
});
