import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { execFile } from "node:child_process";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import { parseKnowledgeDocument } from "../document-parser";

let directory: string;
beforeAll(async () => {
  directory = await mkdtemp(join(tmpdir(), "episteme-acceptance-"));
  await promisify(execFile)(process.env.EPISTEME_FIXTURE_PYTHON ?? "python3", [
    fileURLToPath(new URL("../../../../resources/episteme/fixtures.py", import.meta.url)), directory,
  ]);
}, 30000);
afterAll(async () => { if (directory) await rm(directory, { recursive: true, force: true }); });

describe("real local document execution", () => {
  for (const extension of ["pdf", "docx", "pptx", "xlsx", "html", "png"]) {
    it(`extracts searchable evidence from ${extension}`, async () => {
      const filename = `manual.${extension}`;
      const result = await parseKnowledgeDocument(await readFile(join(directory, filename)), filename);
      expect(result.blocks.map(block => block.text).join("\n")).toContain("PUMP MAINTENANCE");
      expect(result.blocks.every(block => block.location.kind !== "source" || Boolean(block.location.path))).toBe(true);
      if (extension === "html") expect(result.blocks.map(block => block.text).join(" ")).not.toContain("secret");
    }, 30000);
  }
  it("retains all worksheet cells outside the print area and workbook sheet names", async () => {
    const result = await parseKnowledgeDocument(await readFile(join(directory, "wide.xlsx")), "wide.xlsx");
    const tables = result.blocks.filter(block => block.kind === "table");
    expect(tables.map(block => block.headingPath)).toEqual([["Overview"], ["Details"]]);
    expect(tables[0].structure?.rows.at(-1)?.at(-1)).toBe("OUTSIDE PRINT AREA");
    expect(tables[0].structure?.headers).toHaveLength(12);
    expect(tables[0].structure?.rows).toHaveLength(40);
  }, 30000);
  it("uses OCR and page coordinates on an image-only PDF", async () => {
    const result = await parseKnowledgeDocument(await readFile(join(directory, "scan.pdf")), "scan.pdf");
    expect(result.blocks.map(block => block.text).join("\n")).toContain("PUMP MAINTENANCE");
    expect(result.blocks.some(block => block.location.kind === "pdf" && block.location.ocr)).toBe(true);
  }, 30000);
  for (const filename of ["mixed.pdf", "mixed.docx"]) {
    it(`extracts embedded image text and a page highlight from ${filename}`, async () => {
      const result = await parseKnowledgeDocument(await readFile(join(directory, filename)), filename);
      const figure = result.blocks.find(block => block.kind === "image" && block.text.includes("PUMP MAINTENANCE"));
      expect(figure?.location).toMatchObject({ kind: "pdf", page: 1, unit: "point", ocr: true });
      if (filename === "mixed.pdf") expect(figure?.location).toMatchObject({ bbox: [100, 150, 700, 300] });
    }, 30000);
  }
});
