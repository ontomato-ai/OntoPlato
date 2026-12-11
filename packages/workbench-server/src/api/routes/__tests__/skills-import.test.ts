import express from "express";
import { createServer } from "node:http";
import { expect, it, vi } from "vitest";
import { HttpError } from "../../../utils/errors";
import router from "../skills";

vi.mock("../../../i18n", () => ({ t: (key: string) => key, tApp: (key: string) => key }));

vi.mock("../../../services/assistant/definitions", () => ({ filterReadableAgentDefinitions: vi.fn() }));
const mocks = vi.hoisted(() => ({
  importSkill: vi.fn(async () => {
    throw new HttpError(409, "Skill already exists: example", "SKILL_EXISTS", undefined, { params: { skillId: "example" } });
  }),
  previewSkillFile: vi.fn(),
  readSkillFileBytes: vi.fn(),
}));
vi.mock("../../../services/skills/skill-manager", () => ({
  skillManager: mocks,
}));

async function withSkillsRouter(run: (baseUrl: string) => Promise<void>) {
  const app = express();
  app.use((req, _res, next) => { Object.assign(req, { domainId: "test-domain" }); next(); });
  app.use(router);
  const server = createServer(app);
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  try {
    const address = server.address() as import("node:net").AddressInfo;
    await run(`http://127.0.0.1:${address.port}`);
  } finally {
    await new Promise<void>((resolve) => server.close(() => resolve()));
  }
}

it("returns the conflicting skill ID through the import HTTP boundary", async () => {
  await withSkillsRouter(async (baseUrl) => {
    const body = new FormData();
    body.append("file", new Blob(["fixture"]), "skill.zip");
    const response = await fetch(`${baseUrl}/import`, { method: "POST", body });
    expect(response.status).toBe(409);
    expect(await response.json()).toMatchObject({ success: false, error: { code: "SKILL_EXISTS", params: { skillId: "example" } } });
  });
});

it("returns text and binary previews and downloads raw bytes on /:id/file", async () => {
  const docxBytes = Buffer.from([0x50, 0x4b, 0x03, 0x04, 0xff, 0xfe, 0x00, 0x01]);
  mocks.previewSkillFile.mockResolvedValueOnce({ content: "# Skill", binary: false, size: 7 });
  mocks.previewSkillFile.mockResolvedValueOnce({ content: null, binary: true, size: docxBytes.byteLength });
  mocks.readSkillFileBytes.mockResolvedValueOnce(docxBytes);

  await withSkillsRouter(async (baseUrl) => {
    const textResponse = await fetch(`${baseUrl}/example/file?path=SKILL.md`);
    expect(textResponse.status).toBe(200);
    expect(await textResponse.json()).toEqual({ success: true, content: "# Skill", binary: false, size: 7 });

    const binaryResponse = await fetch(`${baseUrl}/example/file?path=templates%2Freport.docx`);
    expect(binaryResponse.status).toBe(200);
    expect(await binaryResponse.json()).toEqual({ success: true, content: null, binary: true, size: docxBytes.byteLength });

    const downloadResponse = await fetch(`${baseUrl}/example/file?path=templates%2Freport.docx&download=true`);
    expect(downloadResponse.status).toBe(200);
    expect(downloadResponse.headers.get("content-type")).toContain("application/octet-stream");
    expect(downloadResponse.headers.get("content-disposition")).toContain("report.docx");
    expect(Buffer.from(await downloadResponse.arrayBuffer()).equals(docxBytes)).toBe(true);
  });
});
