import { afterEach, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ execute: vi.fn(), warn: vi.fn() }));
vi.mock("node:child_process", () => ({
  execFile: Object.assign(vi.fn(), { [Symbol.for("nodejs.util.promisify.custom")]: mocks.execute }),
}));
vi.mock("../../../logging/logger", () => ({ createLogger: () => ({ warn: mocks.warn }) }));
import { parseKnowledgeDocument } from "../document-parser";

afterEach(() => { vi.resetAllMocks(); });

it.each([
  { stdout: JSON.stringify({ error: "PARSER_TIMEOUT: libreoffice" }) },
  { killed: true, signal: "SIGTERM" },
])("reports conversion and complete-parser timeouts without blaming file contents", async failure => {
  mocks.execute.mockRejectedValue(failure);
  await expect(parseKnowledgeDocument(new Uint8Array([1]), "manual.docx", "zh-CN"))
    .rejects.toMatchObject({ status: 422, code: "PARSER_TIMEOUT", message: expect.stringContaining("解析超时") });
  expect(mocks.warn).toHaveBeenCalledWith(expect.stringContaining("code=PARSER_TIMEOUT"));
});

it("keeps invalid content and missing dependencies distinct from timeouts", async () => {
  mocks.execute.mockRejectedValueOnce({ stdout: JSON.stringify({ error: "PARSER_XML_ENTITY" }) });
  await expect(parseKnowledgeDocument(new Uint8Array([1]), "manual.docx"))
    .rejects.toMatchObject({ status: 422, code: "PARSER_FAILED" });
  mocks.execute.mockRejectedValueOnce({ stdout: JSON.stringify({ error: "PARSER_DEPENDENCY_MISSING: libreoffice" }) });
  await expect(parseKnowledgeDocument(new Uint8Array([1]), "manual.docx"))
    .rejects.toMatchObject({ status: 503, code: "PARSER_DEPENDENCY_MISSING" });
});
