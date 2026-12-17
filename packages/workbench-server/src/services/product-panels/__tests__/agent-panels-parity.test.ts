import { readFile } from "node:fs/promises";
import path from "node:path";
import { builtinPanelDir } from "@ontomato/builtin-panels";
import { describe, expect, it } from "vitest";
import * as panelCheck from "@ontomato/contracts/panel-check";

const repoRoot = path.resolve(__dirname, "../../../../../..");

describe("agent-settings and agent-detail builtin panels", () => {
  it("pass builtin panel source checks without authoring violations", async () => {
    const { checkBuiltinPanelSource } = await import(
      path.resolve(repoRoot, "skills/en/ontoplato-panel-builder/scripts/panel-check.mjs")
    );
    const settingsResult = await checkBuiltinPanelSource(
      builtinPanelDir("agent-settings"),
      { ...panelCheck, draftReadOperationIds: [] },
    );
    const detailResult = await checkBuiltinPanelSource(
      builtinPanelDir("agent-detail"),
      { ...panelCheck, draftReadOperationIds: [] },
    );
    expect(settingsResult.panelId).toBe("builtin-product-agent-settings");
    expect(detailResult.panelId).toBe("builtin-product-agent-detail");
  });

  it("wire catalog avatars, deep-linked /new create state, and owner createForm admission", async () => {
    const dir = builtinPanelDir("agent-settings");
    const [json, html, module] = await Promise.all([
      readFile(path.join(dir, "panel.json"), "utf8").then((raw) => JSON.parse(raw)),
      readFile(path.join(dir, "panel.html"), "utf8"),
      readFile(path.join(dir, "panel.mjs"), "utf8"),
    ]);

    expect(json.manifest.state.creating.deepLink).toBe(true);
    expect(json.manifest.members.list.config.columns[0]).toMatchObject({ key: "agentTitle", labelKey: "col.name" });
    expect(html).toContain("#cell-agentTitle=");
    expect(html).toContain("<agent-avatar");
    expect(module).not.toMatch(/AVATAR_APP_ICON_KEYS|AVATAR_COLORS/);
    expect(html).toContain(":disabled=\"createButtonDisabled\"");
    expect(module).toContain("memberContext(\"createForm\")");
    expect(module).toContain("data.use(\"createForm\")");
  });

  it("wire live header draft, section navigation, capability pickers, prompt preview, and clean header", async () => {
    const dir = builtinPanelDir("agent-detail");
    const [json, html, module] = await Promise.all([
      readFile(path.join(dir, "panel.json"), "utf8").then((raw) => JSON.parse(raw)),
      readFile(path.join(dir, "panel.html"), "utf8"),
      readFile(path.join(dir, "panel.mjs"), "utf8"),
    ]);

    expect(json.manifest.members.form.config).toMatchObject({
      actions: "none",
      showChangeSummary: false,
      changeSummaryTitle: "detail.changeSummary",
      presentation: "tabs",
    });
    expect(json.manifest.members.chat).toMatchObject({
      component: "OperationButton",
      target: "selected",
      operation: "agents.createSession",
      config: { triggerOnly: true, labelKey: "action.chatWithAgent" },
    });
    expect(json.manifest.state.selected.leaveWhenRemoved).toBe("catalogPath");
    expect(json.manifest.members.remove).toMatchObject({
      component: "OperationButton",
      target: "selected",
      operation: "agents.delete",
      config: { type: "danger", plain: true, icon: "trash", hideWhenUnavailable: true },
    });
    expect(html).toContain('slot="remove"');
    expect(html).not.toContain("<sdk-dropdown");
    expect(module).not.toContain("onRemoveDone");
    expect(module).not.toContain("usePanelOperation");
    expect(html).toContain('operation="chat.createSession"');
    expect(html).toContain("trigger-only");
    expect(html).toContain('@trigger="openChat"');
    expect(html).toContain(':values="{ title: liveTitle, fallbackTitle: selectedKey }"');
    expect(html).toContain("#leading");

    expect(html).toContain(':draft="detailDraft"');
    expect(html).not.toContain("agent-detail-savebar");
    expect(module).not.toContain("dirtyItemCount");
    expect(module).toContain("option?.locked");

    expect(module).toContain(
      'const SECTION_KEYS = ["basics", "model", "prompt", "capabilities", "data", "sharing"];',
    );
    expect(module).toContain('sharing: "execution"');
    expect(html).toContain(':values="{ activeGroup: activeSection }"');

    expect(html).not.toContain("agent-detail-skill-grid");
    const skillsField = html.match(/<template #field-skills=[\s\S]*?<\/template>/)?.[0] ?? "";
    expect(skillsField).not.toBe("");
    expect(skillsField).toContain("agent-detail-choice-table");
    expect(skillsField).toContain('@click="openSkillPicker(value)"');
    expect(skillsField).toContain('t("skills.addTitle")');
    expect(html).toContain('slot="skillPicker"');
    expect(html).toContain('slot="toolPicker"');
    expect(json.manifest.members.skillPicker).toMatchObject({
      component: "PickerDialog",
      state: { open: "skillPickerOpen", selected: "skillPickerSelected" },
    });
    expect(json.manifest.members.toolPicker).toMatchObject({
      component: "PickerDialog",
      state: { open: "toolPickerOpen", selected: "toolPickerSelected" },
    });

    expect(html).toContain("#field-systemPrompt=");
    expect(html).toContain("<code-editor");
    expect(html).not.toContain(':min-height="560"');
    expect(html).toContain("<markdown-view");

    for (const member of [json.manifest.members.skills, json.manifest.members.tools]) {
      expect(member.name).toContain("数据源");
      expect(member.description).toContain("不绘制");
    }
    expect(module).toContain("memberContext(\"skills\")");
    expect(module).toContain("data.read(\"selected\"");

    expect(html).not.toContain("viewType");
    expect(html).not.toContain("agents.viewType");
    expect(module).not.toContain("viewType");
  });

});
