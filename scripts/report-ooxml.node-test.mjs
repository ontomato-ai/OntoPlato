import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const helper = fileURLToPath(new URL("../packages/skill-scripts/src/report/ooxml.py", import.meta.url));

test("OOXML preserves editable charts, text escaping, table geometry, and package relationships", () => {
  const result = execFileSync("python3", ["-B", "-c", String.raw`
import importlib.util, pathlib, sys, tempfile, zipfile, xml.etree.ElementTree as E
spec = importlib.util.spec_from_file_location("report_ooxml", sys.argv[1])
o = importlib.util.module_from_spec(spec)
spec.loader.exec_module(o)
ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main",
      "p": "http://schemas.openxmlformats.org/presentationml/2006/main"}
with tempfile.TemporaryDirectory() as work:
    deck = o.Deck()
    shapes = o.page_title(deck, 'Quoted "label" & <value>', "Evidence")
    shapes += o.bars(deck, .72, 1.6, 11.9, 2, ["Gain", "Zero", "Loss"], [12, 0, -3], "%")
    shapes.append(deck.table(.72, 4, 11.9, [5.9, 6], [
        ["Item", "Value"], ["Empty", "null"], ["Flag", "false"]], row_h=.4))
    o.footer(deck, shapes, "outputs/example.dataset.json")
    deck.page(shapes)
    deck.page([deck.text(1, 1, 10, 1, [o.para([o.run("مرحبا 中文 0")])], anchor="ctr")])
    target = pathlib.Path(work) / "deck.pptx"
    o.pack(deck, str(target), title='A & "B" <C>')
    assert o.validate(target) == 2
    with zipfile.ZipFile(target) as z:
        root = E.fromstring(z.read("ppt/slides/slide1.xml"))
        text = [x.text for x in root.findall(".//a:t", ns)]
        assert 'Quoted "label" & <value>' in text
        assert "0%" in text and "-3%" in text
        assert "null" in text and "false" in text
        assert not root.findall(".//p:pic", ns)
        assert not any(n.startswith("ppt/media/") for n in z.namelist())
        table = root.find(".//p:graphicFrame/p:xfrm/a:ext", ns)
        assert int(table.get("cy")) == o.E(.36 + .8)
        body = E.fromstring(z.read("ppt/slides/slide2.xml")).find(".//a:bodyPr", ns)
        assert body.get("anchor") == "ctr"
        assert E.fromstring(z.read("docProps/core.xml")).find(
            "{http://purl.org/dc/elements/1.1/}title").text == 'A & "B" <C>'
    bad = pathlib.Path(work) / "bad.pptx"
    with zipfile.ZipFile(target) as source, zipfile.ZipFile(bad, "w") as dest:
        for name in source.namelist():
            if name != "ppt/slideLayouts/slideLayout1.xml":
                dest.writestr(name, source.read(name))
    try:
        o.validate(bad)
    except ValueError as error:
        assert "Missing relationship target" in str(error)
    else:
        raise AssertionError("Broken relationships must be rejected")
print("ok")
`, helper], { encoding: "utf8" });
  assert.equal(result.trim(), "ok");
});

test("OOXML rejects empty presentations and non-finite chart data", () => {
  execFileSync("python3", ["-B", "-c", String.raw`
import importlib.util, sys
spec = importlib.util.spec_from_file_location("report_ooxml", sys.argv[1])
o = importlib.util.module_from_spec(spec)
spec.loader.exec_module(o)
for action in [
    lambda: o.pack(o.Deck(), "unused.pptx"),
    lambda: o.bars(o.Deck(), 0, 0, 10, 4, ["Bad"], [float("nan")]),
    lambda: o.bars(o.Deck(), 0, 0, 10, 4, ["Missing"], []),
    lambda: o.Deck().table(1, 6.5, 10, [5, 5], [["Header", "Header"], ["A", "B"]]),
    lambda: o.Deck().table(1, 1, 10, [5, 5], [["A"]]),
    lambda: o.Deck().table(1, 1, 10, [5, 5], [["Header", "Header"], ["说明" * 2000, "Long"]]),

]:
    try:
        action()
    except ValueError:
        pass
    else:
        raise AssertionError("Invalid input was accepted")
`, helper]);
});
