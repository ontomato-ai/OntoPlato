import { readFileSync } from "node:fs";
import { join } from "node:path";
import { builtinPanelFile } from "@ontomato/builtin-panels";
import { describe, expect, it } from "vitest";
import { agentHostSendRequestSchema } from "@ontomato/contracts/agent-host";
import {
  PAGE_SELECTION_LABEL_MAX,
  pageContextLine,
  pageContextSchema,
  pageSelectionSchema,
  writtenText,
  type PageContext,
} from "@ontomato/contracts/page-context";
import {
  definePanel,
  panelManifestSchema,
  type PanelManifest,
} from "@ontomato/contracts/panel-manifest";
import {
  AGENT_DEFINITION,
  AGENT_SESSION,
  APPLICATION,
  ATTRIBUTE,
  DASHBOARD,
  OBJECT_TYPE,
} from "@ontomato/contracts/platform-object-identifiers";
import { createPanelInstance } from "@ontomato/panel-runtime/core/instance";
import {
  childObjectNameKey,
  objectNameKey,
  panelSelection,
} from "@ontomato/panel-runtime/core/state";

const SESSION_ID = "11111111-1111-4111-8111-111111111111";
const AGENT_ID = "22222222-2222-4222-8222-222222222222";
const APP_ID = "33333333-3333-4333-8333-333333333333";
const VIEW_ID = "44444444-4444-4444-8444-444444444444";

const LONG_FIRST_MESSAGE =
  "Build an analytics dashboard application with multi-region filtering, drill-down charts, and automated alerts.\n\n"
  + "Requirements: "
  + "include revenue trends, order fulfillment latency, cohort retention, regional comparisons, and exportable reports. ".repeat(8);

function readStateOnlyManifest(filePath: string): PanelManifest {
  const raw = JSON.parse(readFileSync(filePath, "utf8")) as {
    manifest: { state: PanelManifest["state"] };
  };
  return panelManifestSchema.parse({ state: raw.manifest.state, members: {} });
}

function makeInstance(manifest: PanelManifest, url: string, label: string, initial: Record<string, unknown> = {}) {
  return createPanelInstance(manifest, {
    pageKey: "test-page",
    url: () => url,
    label: () => label,
    initial: initial as Record<string, never>,
    operations: {
      describe: async () => { throw new Error("unused"); },
      read: async () => { throw new Error("unused"); },
      upload: async () => { throw new Error("unused"); },
      prepare: async () => { throw new Error("unused"); },
    },
    confirmOperation: async () => { throw new Error("unused"); },
    readProjection: async () => { throw new Error("unused"); },
    text: (key) => key,
    translate: (key) => key,
  });
}

function parseSendPayload(pageContext: PageContext) {
  return agentHostSendRequestSchema.parse({
    message: "Please change the header color to blue",
    presentationBinding: {
      viewId: VIEW_ID,
      initialPage: {
        kind: "page",
        ...pageContext,
      },
    },
  });
}

describe("panelSelection label formatting", () => {
  it("preserves short object, object-union, and child-object labels verbatim", () => {
    const manifest = definePanel({
      state: {
        session: { type: { kind: "object", objectType: AGENT_SESSION } },
        picked: { type: { kind: "object-union", objectTypes: [OBJECT_TYPE, APPLICATION] } },
        card: { type: { kind: "child-object", parentType: DASHBOARD, collection: "cards" } },
      },
      members: {},
    });
    const parent = { objectType: DASHBOARD, primaryKey: "dash-1" };
    const names = new Map<string, string>([
      [objectNameKey(AGENT_SESSION, SESSION_ID), "Quarterly revenue review"],
      [objectNameKey(OBJECT_TYPE, "Order"), "Sales Order"],
      [objectNameKey(DASHBOARD, "dash-1"), "Executive Overview"],
      [childObjectNameKey(parent, "cards", "card-1"), "Total Revenue"],
    ]);

    const selections = panelSelection(
      manifest,
      {
        session: { className: AGENT_SESSION, primaryKey: SESSION_ID },
        picked: { className: OBJECT_TYPE, primaryKey: "Order" },
        card: { parent, primaryKey: "card-1" },
      },
      names,
      (key) => {
        if (key === "platformOntology.types.objectType") return "Object Type";
        if (key === "platformOntology.types.dashboard") return "Dashboard";
        return key;
      },
    );

    expect(selections).toEqual([
      {
        kind: AGENT_SESSION,
        id: SESSION_ID,
        label: `Quarterly revenue review (${AGENT_SESSION} ${SESSION_ID})`,
      },
      {
        kind: OBJECT_TYPE,
        id: "Order",
        label: `Object Type Sales Order (${OBJECT_TYPE} Order)`,
      },
      {
        kind: "child-object",
        parent,
        collection: "cards",
        id: "card-1",
        label: "Dashboard Executive Overview / Total Revenue (card-1)",
      },
    ]);
    for (const item of selections) {
      expect(() => pageSelectionSchema.parse(item)).not.toThrow();
    }
  });

  it("shortens long multi-line session titles to a concise single-line label while preserving type and key", () => {
    expect(LONG_FIRST_MESSAGE.length).toBeGreaterThan(800);
    const manifest = definePanel({
      state: {
        selectedSession: { type: { kind: "object", objectType: AGENT_SESSION } },
      },
      members: {},
    });
    const names = new Map<string, string>([
      [objectNameKey(AGENT_SESSION, SESSION_ID), LONG_FIRST_MESSAGE],
    ]);

    const [selection] = panelSelection(
      manifest,
      { selectedSession: { className: AGENT_SESSION, primaryKey: SESSION_ID } },
      names,
      (key) => key,
    );

    expect(selection).toBeDefined();
    expect(selection!.label.length).toBeLessThanOrEqual(PAGE_SELECTION_LABEL_MAX);
    expect(selection!.label).not.toMatch(/[\r\n]/);
    expect(selection!.label).toContain("…");
    expect(selection!.label).toContain(`(${AGENT_SESSION} ${SESSION_ID})`);
    expect(() => pageSelectionSchema.parse(selection)).not.toThrow();
  });

  it("does not split UTF-16 surrogate pairs and falls back cleanly on whitespace-only names or extreme keys", () => {
    const emojiTitle = `${"A".repeat(118)}🚀${"B".repeat(400)}`;
    const longKey = "k".repeat(700);
    const manifest = definePanel({
      state: {
        emoji: { type: { kind: "object", objectType: AGENT_SESSION } },
        blank: { type: { kind: "object", objectType: AGENT_SESSION } },
        extremeKey: { type: { kind: "object", objectType: ATTRIBUTE } },
        unionLong: { type: { kind: "object-union", objectTypes: [OBJECT_TYPE, APPLICATION] } },
        childLong: { type: { kind: "child-object", parentType: DASHBOARD, collection: "cards" } },
      },
      members: {},
    });
    const parent = { objectType: DASHBOARD, primaryKey: "dash-1" };
    const names = new Map<string, string>([
      [objectNameKey(AGENT_SESSION, SESSION_ID), emojiTitle],
      [objectNameKey(AGENT_SESSION, AGENT_ID), "   \n\t  "],
      [objectNameKey(ATTRIBUTE, longKey), "Long name for extreme key"],
      [objectNameKey(OBJECT_TYPE, "Order"), "P".repeat(900)],
      [objectNameKey(DASHBOARD, "dash-1"), "D".repeat(900)],
      [childObjectNameKey(parent, "cards", "card_1"), "C".repeat(900)],
    ]);

    const selections = panelSelection(
      manifest,
      {
        emoji: { className: AGENT_SESSION, primaryKey: SESSION_ID },
        blank: { className: AGENT_SESSION, primaryKey: AGENT_ID },
        extremeKey: { className: ATTRIBUTE, primaryKey: longKey },
        unionLong: { className: OBJECT_TYPE, primaryKey: "Order" },
        childLong: { parent, primaryKey: "card_1" },
      },
      names,
      (key) => key,
    );

    expect(selections).toHaveLength(5);
    const [emojiSelection, blankSelection, extremeSelection, unionSelection, childSelection] = selections;
    expect(emojiSelection!.label).toBe(`${"A".repeat(118)}… (${AGENT_SESSION} ${SESSION_ID})`);
    expect(emojiSelection!.label).not.toMatch(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/);
    expect(blankSelection!.label).toBe(`${AGENT_SESSION} ${AGENT_ID}`);
    expect(extremeSelection!.label.length).toBeLessThanOrEqual(PAGE_SELECTION_LABEL_MAX);
    expect(unionSelection!.label.length).toBeLessThanOrEqual(PAGE_SELECTION_LABEL_MAX);
    expect(unionSelection!.label).toContain(`(${OBJECT_TYPE} Order)`);
    expect(childSelection!.label.length).toBeLessThanOrEqual(PAGE_SELECTION_LABEL_MAX);
    expect(childSelection!.label).toContain("(card_1)");
    for (const item of selections) {
      expect(() => pageSelectionSchema.parse(item)).not.toThrow();
    }
  });
});

describe("long conversation titles across panel page paths", () => {
  it("keeps app-builder pageContext valid for both new long-first-message and pre-existing long-title follow-ups", () => {
    const manifest = readStateOnlyManifest(builtinPanelFile("app-builder", "panel.json"));

    // New conversation: round 1 starts without selectedSession, then binds and names the session after admission.
    const fresh = makeInstance(manifest, "/app-builder", "App Builder", {
      app: { className: APPLICATION, primaryKey: APP_ID },
      agentTarget: { className: AGENT_DEFINITION, primaryKey: AGENT_ID },
    });
    fresh.nameObjects(APPLICATION, [{ primaryKey: APP_ID, label: "Sales Analytics" }]);
    fresh.nameObjects(AGENT_DEFINITION, [{ primaryKey: AGENT_ID, label: "App Builder" }]);
    expect(() => parseSendPayload(fresh.pageContext.value)).not.toThrow();

    fresh.state.setState({
      session: SESSION_ID,
      selectedSession: { className: AGENT_SESSION, primaryKey: SESSION_ID },
    });
    fresh.nameObjects(AGENT_SESSION, [{ primaryKey: SESSION_ID, label: LONG_FIRST_MESSAGE }]);

    const freshParsed = parseSendPayload(fresh.pageContext.value);
    const freshSessionSelection = freshParsed.presentationBinding?.initialPage?.selection.find(
      (item) => item.kind === AGENT_SESSION && item.id === SESSION_ID,
    );
    expect(freshSessionSelection?.label.length).toBeLessThanOrEqual(PAGE_SELECTION_LABEL_MAX);
    expect(freshSessionSelection?.label).toContain(`(${AGENT_SESSION} ${SESSION_ID})`);

    // Existing pre-fix conversation already stored with a >800-char multi-line title.
    const existing = makeInstance(manifest, `/app-builder?session=${SESSION_ID}`, "App Builder", {
      app: { className: APPLICATION, primaryKey: APP_ID },
      agentTarget: { className: AGENT_DEFINITION, primaryKey: AGENT_ID },
      session: SESSION_ID,
      selectedSession: { className: AGENT_SESSION, primaryKey: SESSION_ID },
    });
    existing.nameObjects(AGENT_SESSION, [{ primaryKey: SESSION_ID, label: LONG_FIRST_MESSAGE }]);
    expect(() => pageContextSchema.parse(existing.pageContext.value)).not.toThrow();
    expect(() => parseSendPayload(existing.pageContext.value)).not.toThrow();

    // Multi-line titles must never break pageContextLine / writtenText round-trip stripping.
    const prompts = {
      page: ({ label, url }: { label: string; url: string }) => `Current page: ${label} (${url})`,
      pageAddress: (url: string) => `Current page: ${url}`,
      selection: (label: string) => `Selected: ${label}`,
      file: ({ label, path }: { label: string; path: string }) => `Current file: ${label} (${path})`,
      closed: "Current page: closed",
    };
    const contextLine = pageContextLine(existing.pageContext.value, prompts, true);
    expect(contextLine).not.toMatch(/[\r\n]/);
    expect(writtenText(`Follow-up question\n\n${contextLine}`, prompts)).toBe("Follow-up question");
  });

  it("keeps applications/data-agent workbench pageContext valid for long-title conversations", () => {
    const manifest = readStateOnlyManifest(join(__dirname, "../../../..", "applications/data-agent/panels/data-agent-workbench/panel.json"));
    const singleLineLongTitle = "Analyze monthly revenue across all regions and compare against last year ".repeat(14);
    expect(singleLineLongTitle.length).toBeGreaterThan(800);

    const instance = makeInstance(
      manifest,
      `/applications/app-data-agent-workbench/workbench?sessionId=${SESSION_ID}`,
      "DataAgent Workbench",
      {
        agentId: AGENT_ID,
        sessionId: SESSION_ID,
        agent: { className: AGENT_DEFINITION, primaryKey: AGENT_ID },
        session: { className: AGENT_SESSION, primaryKey: SESSION_ID },
      },
    );
    instance.nameObjects(AGENT_DEFINITION, [{ primaryKey: AGENT_ID, label: "Data Analyst" }]);
    instance.nameObjects(AGENT_SESSION, [{ primaryKey: SESSION_ID, label: singleLineLongTitle }]);

    expect(() => pageContextSchema.parse(instance.pageContext.value)).not.toThrow();
    const parsed = parseSendPayload(instance.pageContext.value);
    const sessionSelection = parsed.presentationBinding?.initialPage?.selection.find(
      (item) => item.kind === AGENT_SESSION && item.id === SESSION_ID,
    );
    expect(sessionSelection?.label.length).toBeLessThanOrEqual(PAGE_SELECTION_LABEL_MAX);
    expect(sessionSelection?.label).toContain(`(${AGENT_SESSION} ${SESSION_ID})`);
  });

  it("keeps agents-conversation pageContext valid when sessionTarget has a long title", () => {
    const manifest = readStateOnlyManifest(builtinPanelFile("agents-conversation", "panel.json"));
    const instance = makeInstance(manifest, "/agents/chat", "Conversation", {
      agentTarget: { className: AGENT_DEFINITION, primaryKey: AGENT_ID },
      sessionTarget: { className: AGENT_SESSION, primaryKey: SESSION_ID },
    });
    instance.nameObjects(AGENT_SESSION, [{ primaryKey: SESSION_ID, label: LONG_FIRST_MESSAGE }]);

    expect(() => pageContextSchema.parse(instance.pageContext.value)).not.toThrow();
    expect(() => parseSendPayload(instance.pageContext.value)).not.toThrow();
  });
});
