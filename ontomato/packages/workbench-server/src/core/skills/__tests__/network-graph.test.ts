import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { afterAll, expect, it, vi } from "vitest";
import { platformSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { installContentLayout } from "../../../content/layout";
import { configureI18n } from "../../../i18n";
import { en, enLocaleMeta } from "../../../i18n/locales/en";

vi.mock("../../../logging/logger", () => ({ createLogger: () => ({ debug() {}, info() {}, warn() {}, error() {} }) }));
configureI18n({
  defaultLocale: "en",
  appTextLocale: "en",
  languageSwitchEnabled: true,
  packs: { en: { ...enLocaleMeta, messages: en }, "zh-CN": { ...enLocaleMeta, messages: en } },
});

const root = await fs.mkdtemp(path.join(os.tmpdir(), "platform-skills-registry-"));
const skillsDir = path.join(root, "skills");
for (const [lang, heading] of [["en", "Chart Builder"], ["zh", "图表生成"]] as const) {
  const chartDir = path.join(skillsDir, lang, "ontoplato-chart");
  await fs.mkdir(chartDir, { recursive: true });
  await fs.writeFile(
    path.join(chartDir, "SKILL.md"),
    `---\nname: ontoplato-chart\ndescription: Chart skill (${lang})\n---\n# ${heading}\n\nBody.\n`,
  );
  const opsDir = path.join(skillsDir, lang, "ontoplato-ops-diagnosis");
  await fs.mkdir(opsDir, { recursive: true });
  await fs.writeFile(
    path.join(opsDir, "SKILL.md"),
    `---\nname: ontoplato-ops-diagnosis\ndescription: Ops skill (${lang})\n---\n# Ops (${lang})\n`,
  );
  await fs.writeFile(
    path.join(opsDir, "ontoplato.json"),
    JSON.stringify({ callbacks: ["diagnosis-evidence"], selectionScope: "system-only" }),
  );
}

installContentLayout({ runtimeRoot: root, prompts: [], knowledgeRoot: root, runtimeResources: [], skillsRoot: skillsDir });
const { DomainSkillRegistryManager } = await import("../registry/manager");
const manager = new DomainSkillRegistryManager();

afterAll(async () => {
  await fs.rm(root, { recursive: true, force: true });
});

it("lists platform skills under provider platform with locale-aware H1 titles and ontoplato.json metadata", async () => {
  for (const domain of ["first", "second"]) {
    const enRegistry = await manager.forDomain(domain, "en");
    const enChart = enRegistry.getSkillByRef(platformSkillRef("ontoplato-chart"));
    expect(enChart?.source.kind).toBe("public");
    expect(enChart?.displayTitle).toBe("Chart Builder");
    expect(enChart?.config).toEqual({ callbacks: [], selectionScope: "all" });
    expect(enChart?.selectionRestricted).toBeUndefined();

    const enOps = enRegistry.getSkillById("ontoplato-ops-diagnosis");
    expect(enOps?.config).toEqual({ callbacks: ["diagnosis-evidence"], selectionScope: "system-only" });
    expect(enOps?.selectionRestricted).toBe(true);

    const zhRegistry = await manager.forDomain(domain, "zh-CN");
    expect(zhRegistry.getSkillById("ontoplato-chart")?.displayTitle).toBe("图表生成");
    await expect(fs.stat(manager.getDomainSkillsRoot(domain))).rejects.toMatchObject({ code: "ENOENT" });
  }
});
