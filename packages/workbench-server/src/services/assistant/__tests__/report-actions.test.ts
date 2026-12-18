import { beforeEach, expect, it, vi } from "vitest";
import { panelDownloadFileSchema } from "@ontomato/contracts/panel-download";

const mocks = vi.hoisted(() => ({
  artifact: vi.fn(), content: vi.fn(), resolve: vi.fn(), exportMarkdown: vi.fn(), pdf: vi.fn(),
}));
vi.mock("../service", () => ({ assistantService: {
  artifact: mocks.artifact, content: mocks.content, resolve: mocks.resolve,
} }));
vi.mock("../export", () => ({ exportMarkdown: mocks.exportMarkdown }));
vi.mock("../../analysis-agent/delivery/pdf-export", () => ({ exportMarkdownPdf: mocks.pdf }));

import { downloadAssistantReport } from "../report-actions";

const owner = { userId: "reader", domainId: "tenant" };
const report = { id: "report", path: "outputs/reports/sales/report.md", runId: "original-run" };
const markdown = (value: string) => mocks.content.mockResolvedValue(Buffer.from(value));

beforeEach(() => {
  vi.resetAllMocks();
  mocks.artifact.mockResolvedValue(report);
});

it("exports the opened report snapshot with its original run and reference rendering", async () => {
  markdown("# Sales\n");
  mocks.exportMarkdown.mockResolvedValue("# Sales with rendered evidence");
  mocks.pdf.mockResolvedValue(Buffer.from("%PDF-"));
  await expect(downloadAssistantReport("session", report.id, owner, "zh-CN")).resolves.toEqual({
    bytes: Buffer.from("%PDF-"), fileName: "report.pdf",
  });
  expect(mocks.exportMarkdown).toHaveBeenCalledWith("session", report.runId, "# Sales\n", owner, undefined, undefined, "zh-CN", expect.any(Object));
  expect(mocks.pdf).toHaveBeenCalledWith(expect.objectContaining({ markdown: "# Sales with rendered evidence", offline: true }));
});

it.each([
  [". .销售", "销售.pdf"],
  ["...", "report.pdf"],
  ["a".repeat(250) + "😀extra", "a".repeat(250) + ".pdf"],
])("returns a valid PDF attachment name for an unusual report basename", async (title, expected) => {
  mocks.artifact.mockResolvedValue({ ...report, path: `outputs/${title}.md` });
  markdown("# Sales");
  mocks.exportMarkdown.mockResolvedValue("# Sales");
  const bytes = new Uint8Array([37, 80, 68, 70]);
  mocks.pdf.mockResolvedValue(bytes);
  const file = await downloadAssistantReport("session", report.id, owner);
  expect(panelDownloadFileSchema.parse({ bytes: file.bytes, mime: "application/pdf", suggestedName: file.fileName }))
    .toMatchObject({ suggestedName: expected });
});
