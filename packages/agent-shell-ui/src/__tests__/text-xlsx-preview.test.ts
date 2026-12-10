// @vitest-environment jsdom
import JSZip from "jszip";
import { createApp, h, nextTick, ref } from "vue";
import { expect, it } from "vitest";
import { resolveArtifactRenderer } from "../artifacts";
import { defaultArtifactRenderers } from "../renderers";
import TextRenderer from "../renderers/TextRenderer.vue";
import XlsRenderer from "../renderers/XlsRenderer.vue";
import { decodePlainText } from "../renderers/text-preview";
import { readXlsxSheets } from "../renderers/xlsx-sheets";
import { shellContextKey, type ShellContext } from "../context";

const MAIN = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"';
const REL = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"';

async function workbook() {
  const zip = new JSZip();
  zip.file("xl/workbook.xml", `<workbook ${MAIN} ${REL}><sheets>
    <sheet name="成绩" sheetId="1" r:id="rId1"/><sheet name="Second" sheetId="2" r:id="rId2"/></sheets></workbook>`);
  zip.file("xl/_rels/workbook.xml.rels", `<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
    <Relationship Id="rId1" Type="worksheet" Target="worksheets/sheet1.xml"/>
    <Relationship Id="rId2" Type="worksheet" Target="/xl/worksheets/sheet2.xml"/></Relationships>`);
  zip.file("xl/sharedStrings.xml", `<sst ${MAIN}><si><t>姓名</t></si><si><t>分数</t></si>
    <si><r><t>张</t></r><r><t>三</t></r><rPh><t>ちょう</t></rPh></si></sst>`);
  zip.file("xl/styles.xml", `<styleSheet ${MAIN}><numFmts><numFmt numFmtId="164" formatCode="yyyy&quot;年&quot;m&quot;月&quot;d&quot;日&quot;"/></numFmts>
    <cellXfs><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="164"/><xf numFmtId="20"/></cellXfs></styleSheet>`);
  zip.file("xl/worksheets/sheet1.xml", `<worksheet ${MAIN}><sheetData>
    <row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="C1" t="inlineStr"><is><t>翻倍</t></is></c><c r="D1" t="inlineStr"><is><t>日期</t></is></c></row>
    <row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>2</v></c><c r="C2"><f>B2*2</f><v>4</v></c><c r="D2" s="1"><v>46000</v></c></row>
    <row r="4"><c r="B4" t="b"><v>1</v></c><c r="D4" s="2"><v>46001.5</v></c><c r="E4" s="3"><v>0.25</v></c></row>
  </sheetData></worksheet>`);
  zip.file("xl/worksheets/sheet2.xml", `<worksheet ${MAIN}><sheetData/></worksheet>`);
  return zip.generateAsync({ type: "arraybuffer" });
}

it("decodes UTF-8 text, falls back to GB18030, and keeps a character cut by the limit from forcing the fallback", () => {
  expect(decodePlainText(new TextEncoder().encode("项目代号 TXT-2290"))).toEqual({ text: "项目代号 TXT-2290", truncated: false });
  // "中文" saved as GBK.
  expect(decodePlainText(new Uint8Array([0xd6, 0xd0, 0xce, 0xc4]))).toEqual({ text: "中文", truncated: false });
  const utf8 = new TextEncoder().encode("ab中");
  expect(decodePlainText(utf8, 4)).toEqual({ text: "ab", truncated: true });
});

it("reads every sheet with shared, rich and inline strings, saved formula results, booleans, dates and gaps", async () => {
  const [first, second] = await readXlsxSheets(await workbook());
  expect(first!.name).toBe("成绩");
  expect(first!.truncated).toBe(false);
  expect(first!.table!.columns).toEqual(["姓名", "分数", "翻倍", "日期", ""]);
  expect(first!.table!.rows).toEqual([
    ["张三", "2", "4", "2025-12-09", ""],
    ["", "", "", "", ""],
    ["", "TRUE", "", "2025-12-10 12:00:00", "06:00:00"],
  ]);
  expect(first!.table!.values![0]).toEqual(["张三", 2, 4, "2025-12-09", null]);
  expect(second).toEqual({ name: "Second", table: null, truncated: false });
});

it("shows only the first rows and columns of a large sheet and says so", async () => {
  const [first] = await readXlsxSheets(await workbook(), { maxRows: 2, maxColumns: 2 });
  expect(first!.truncated).toBe(true);
  expect(first!.table).toEqual({ columns: ["姓名", "分数"], rows: [["张三", "2"]], values: [["张三", 2]] });
});

it("previews .xlsx, .txt and .log by default and gives .xls its own unsupported card", () => {
  const pick = (path: string) => resolveArtifactRenderer(path, [], defaultArtifactRenderers).component;
  expect(pick("inputs/a.xlsx")).toBeDefined();
  expect(pick("inputs/a.xls")).toBe(XlsRenderer);
  expect(pick("inputs/a.txt")).toBe(TextRenderer);
  expect(pick("outputs/run.LOG")).toBe(TextRenderer);
});

it("renders plain text in a monospace block and the .xls note above its file card", async () => {
  const labels = { loading: "Loading", emptyFile: "Empty", previewTruncatedText: (size: string) => `first ${size}`,
    previewXlsUnsupported: "No .xls preview", download: "Download" };
  for (const [component, path, body] of [[TextRenderer, "inputs/a.txt", "line 1\nline 2"], [XlsRenderer, "inputs/a.xls", "x"]] as const) {
    const root = document.createElement("div");
    const app = createApp({ render: () => h(component, {
      artifact: { id: "a1", runId: "r1", path, size: 13, createdAt: "2026-12-11T00:00:00.000Z" } as never,
      referenceRunId: "r1", title: path, presentation: "panel", read: async () => new Blob([body]),
    }) });
    app.provide(shellContextKey, { labels: ref(labels) } as unknown as ShellContext);
    app.mount(root);
    await new Promise((resolve) => setTimeout(resolve));
    await nextTick();
    if (component === TextRenderer) expect(root.querySelector("pre.text")?.textContent).toBe("line 1\nline 2");
    else expect(root.querySelector(".note")?.textContent).toBe("No .xls preview");
    app.unmount();
  }
});
