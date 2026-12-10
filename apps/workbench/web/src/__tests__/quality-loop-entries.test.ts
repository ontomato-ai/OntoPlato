import { afterEach, describe, expect, it, vi } from "vitest";
import { h, nextTick } from "vue";
import { createMemoryHistory, createRouter, RouterView } from "vue-router";
import { appsSdkComponentCatalogEntrySchema } from "@ontomato/contracts/apps-sdk";
import { expandPanelAuthoringMember } from "@ontomato/contracts/panel-authoring-expansion";
import { panelAuthoringManifestSchema } from "@ontomato/contracts/panel-authoring";
import { definePanel, type PanelOperationCall } from "@ontomato/contracts/panel-manifest";
import type { ProductPanelReadRequest } from "@ontomato/contracts/panel-host";
import { currentPanelRecordSchema, type ProductProjection } from "@ontomato/contracts/product-panels";
import {
  AUTOTEST_CASE_SET,
  BUILD_TURN_EVIDENCE,
  CREATE_AUTOTEST_CASE_SET,
  DOWNLOAD_TURN_EVIDENCE,
  EXPORT_FEEDBACK,
  FEEDBACK_RECORD,
  TURN_EVIDENCE,
  platformObjectTypes,
} from "@ontomato/contracts/platform-object-types";
import { platformTypeTableEntrySchema } from "@ontomato/contracts/platform-type-table";
import { components } from "../../../../../packages/apps-sdk/src/catalogue";
import { useApplicationCatalog } from "../../../../../packages/platform-web/src/catalog";
import PanelApplicationRoute from "../../../../../packages/platform-web/src/pages/PanelApplicationRoute.vue";
import feedbackSource from "../../../../../packages/platform-admin/resources/builtin-panels/feedback/panel.json";
import feedbackHtml from "../../../../../packages/platform-admin/resources/builtin-panels/feedback/panel.html?raw";
import feedbackModule from "../../../../../packages/platform-admin/resources/builtin-panels/feedback/panel.mjs?raw";
import turnSource from "../../../../../packages/platform-admin/resources/builtin-panels/ops-turn-evidence/panel.json";
import turnHtml from "../../../../../packages/platform-admin/resources/builtin-panels/ops-turn-evidence/panel.html?raw";
import turnModule from "../../../../../packages/platform-admin/resources/builtin-panels/ops-turn-evidence/panel.mjs?raw";
import {
  humanIntents,
  installPlatform,
  leaveFrame,
  mountPlatformPage,
  nothingAt,
  panelAnswer,
  panelRecord,
  panelSnapshot,
  panelUse,
  type Sent,
} from "./panel-frame";

const appId = "operations";
const feedbackUse = panelUse("user-feedback", "user-feedback", "builtin-product-feedback", "/ops/feedback");
const turnUse = panelUse("ops-turn-evidence", "ops-turn-evidence", "builtin-product-ops-turn-evidence", "/ops/turn");
const uses = [feedbackUse, turnUse];
const SAVE_CASE_SET = `${AUTOTEST_CASE_SET}.save`;
const TARGETLESS = new Set([CREATE_AUTOTEST_CASE_SET, EXPORT_FEEDBACK, BUILD_TURN_EVIDENCE]);
const READS = new Set([EXPORT_FEEDBACK, DOWNLOAD_TURN_EVIDENCE]);

const objectTypes = Object.fromEntries(
  Object.entries(platformObjectTypes).map(([type, entry]) => [
    type,
    platformTypeTableEntrySchema.parse({
      ...entry,
      operations: entry.operations?.map((id) => ({
        id,
        kind: id === SAVE_CASE_SET ? "form.save" : "action",
        effect: READS.has(id) ? "read" : "write",
        batch: false,
        inputSchema: {},
        target: TARGETLESS.has(id) ? { source: "none" } : { source: "input", input: "target" },
      })),
    }),
  ]),
);

const catalogue = components.map((component) =>
  appsSdkComponentCatalogEntrySchema.parse({ ...component, ports: { props: [], events: [], slots: [] } }),
);

function buildPanel(panelId: string, source: typeof feedbackSource | typeof turnSource, html: string, module: string) {
  const { members: authoring, ...manifest } = panelAuthoringManifestSchema.parse(source.manifest);
  const projections = new Map<string, ProductProjection>();
  const members = Object.fromEntries(
    Object.entries(authoring).map(([memberName, definition]) => {
      if (!("component" in definition)) throw new Error(`Expected authored projection for ${memberName}`);
      const { projection, placement } = expandPanelAuthoringMember(memberName, definition, {
        state: manifest.state, typeTable: { objectTypes }, components: catalogue,
      });
      projections.set(definition.id!, {
        ...projection, id: definition.id!, name: memberName, description: memberName, visibility: "platform",
        domainId: null, ownerId: null, editable: false, revision: 1,
        createdAt: "2026-12-10T00:00:00Z", updatedAt: "2026-12-10T00:00:00Z",
      });
      return [memberName, { ...placement, target: { projectionId: definition.id! } }];
    }),
  );
  return {
    panel: currentPanelRecordSchema.parse({
      ...panelRecord(panelId, panelId, definePanel({ ...manifest, members })),
      visibility: "platform" as const, domainId: null, ownerId: null, editable: false,
      content: { ...source.content, html, module },
    }),
    projections,
  };
}

const builtFeedback = buildPanel(feedbackUse.panelId, feedbackSource, feedbackHtml, feedbackModule);
const builtTurn = buildPanel(turnUse.panelId, turnSource, turnHtml, turnModule);

const feedbackId = "0b8c1d1e-58c6-4c0e-9c55-0c7f7a2b1e01";
const turnKey = "turn.threadA.1";
const question = "Which region grew most last quarter?";
const caseSet = { className: AUTOTEST_CASE_SET, primaryKey: "set-1", label: "Regression" };

const ready = (value: unknown) => Response.json({ status: "ready", value });
const descriptor = (handlerRef: string, kind: "action" | "form.save", target: object) =>
  ({ kind, handlerRef, label: handlerRef, effect: "write", target, inputSchema: {}, resultSchema: {}, batch: false });

/** What the owners admit each member: the case set writes, the save only once a set is chosen. */
function admitted(member: string, inputs: Record<string, unknown>) {
  if (member === "createCaseSet") return { create: descriptor(CREATE_AUTOTEST_CASE_SET, "action", { source: "none" }) };
  if (member === "appendCase" && inputs.target) return { save: descriptor(SAVE_CASE_SET, "form.save", { source: "input", input: "target" }) };
  return {};
}

/** The owners' answers to the panel's data reads, the reader holding the given case set rights. */
function answerRead(req: ProductPanelReadRequest, rights: { create: boolean; change: boolean }) {
  if ("operations" in req) return ready(admitted(req.memberPath.at(-1)!.member, req.inputs));
  const member = req.memberPath.at(-1)!.member;
  if (member === "caseSetAccess")
    return ready({ className: AUTOTEST_CASE_SET, primaryKey: "writeAccess", label: "", fields: {}, outputs: rights });
  if (member === "caseSetPicker") return ready([{ ...caseSet, fields: { caseCount: 2 } }]);
  if (member === "caseSetSize")
    return ready({ ...caseSet, fields: { caseCountText: "2 cases" }, outputs: { caseCount: 2 } });
  if (member === "list")
    return ready({ rows: [{ className: FEEDBACK_RECORD, primaryKey: feedbackId, label: "Wrong region", fields: { userInputPreview: question } }], total: 1 });
  if (member === "detail")
    return ready({ className: FEEDBACK_RECORD, primaryKey: feedbackId, label: "Wrong region", fields: { userInput: question }, outputs: { userInput: question } });
  if (member === "turns")
    return ready([{ className: TURN_EVIDENCE, primaryKey: turnKey, label: question, fields: { turnKey, status: "ready", kept: false } }]);
  if (member === "detailHeader")
    return ready({
      className: TURN_EVIDENCE, primaryKey: turnKey, label: question, fields: { turnKey, status: "ready", kept: false, hasEvidence: true },
      outputs: { status: "ready", kept: false, hasEvidence: true, question },
    });
  return Response.json({ status: "empty" });
}

let unmount: (() => void) | null = null;

afterEach(() => {
  unmount?.();
  unmount = null;
  leaveFrame();
  useApplicationCatalog().applications.value = [];
  vi.restoreAllMocks();
  document.body.innerHTML = "";
});

async function open(
  use: typeof feedbackUse, built: ReturnType<typeof buildPanel>, path: string,
  rights: { create: boolean; change: boolean }, writes: (operationId: string, call: PanelOperationCall) => unknown = () => undefined,
) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{
      path: "/",
      component: { render: () => h(RouterView) },
      children: uses.map(entry => ({ path: entry.path, component: PanelApplicationRoute, props: { applicationId: appId } })),
    }],
  });
  const intents = humanIntents(writes, { source: "input", input: "target" }, { admitted });
  installPlatform(async (sent: Sent) => {
    const handled = intents(sent);
    if (handled) return handled;
    if (sent.path === "/api/product-panels/application-entry") {
      return Response.json({
        applicationId: appId, use, allowStandalone: false, frame: null, content: null,
        menu: { singleEntry: false, groups: [], panelUses: uses },
      });
    }
    if (sent.path === `/api/data-query/platform/applications/${appId}/panel-uses`)
      return Response.json({ data: { applicationId: appId, entry: { path: "/ops/feedback", renderer: "operations" }, panelUses: uses } });
    if (sent.path === `/api/product-panels/${use.panelId}`) return panelAnswer(built.panel, sent);
    if (sent.path === `/api/product-panels/${use.panelId}/snapshot`) return panelSnapshot(built.panel, Object.fromEntries(built.projections), sent);
    if (sent.path.startsWith("/api/product-projections/")) {
      const projection = built.projections.get(decodeURIComponent(sent.path.slice("/api/product-projections/".length)));
      if (projection) return Response.json({ projection });
    }
    if (sent.path === "/api/product-panels/read") return answerRead(sent.body as ProductPanelReadRequest, rights);
    if (sent.path === "/api/product-panels/read-batch") {
      const { reads } = sent.body as { reads: ProductPanelReadRequest[] };
      return Response.json({ results: await Promise.all(reads.map(req => answerRead(req, rights).json())) });
    }
    if (sent.path === "/api/product-panels/page-skill")
      return Response.json({ pageKey: use.pageKey, applicationId: appId, useId: use.id, panelId: use.panelId, skills: [] });
    return nothingAt(sent);
  }, router);
  useApplicationCatalog().applications.value = [{
    id: appId, kind: "native", rail: "bottom", category: "admin", sort: 30,
    entry: { path: "/ops/feedback", renderer: "operations" }, scheduleAdapter: null, releaseId: null,
    names: { en: "Quality diagnosis" }, descriptions: {}, icon: "activity", panelUses: uses,
  }];
  await router.push(path);
  await router.isReady();
  const mounted = mountPlatformPage(() => h(RouterView), router);
  unmount = () => {
    mounted.app.unmount();
    mounted.element.remove();
  };
  return { root: mounted.element, router };
}

const buttonNamed = (scope: ParentNode, name: string) =>
  [...scope.querySelectorAll<HTMLButtonElement>("button")].find(button => button.textContent?.trim() === name);
const addCaseDialog = () => document.querySelector<HTMLElement>(".add-case-form")?.closest<HTMLElement>(".el-dialog") ?? null;
const field = (label: string) => [...document.querySelectorAll<HTMLElement>(".add-case-field")]
  .find(item => item.querySelector(".add-case-label")?.textContent?.trim() === label)!;
const textarea = (label: string) => field(label).querySelector<HTMLTextAreaElement>("textarea")!;

async function type(label: string, value: string) {
  const input = textarea(label);
  input.value = value;
  input.dispatchEvent(new Event("input", { bubbles: true }));
  await nextTick();
}

describe("adding a question to a test case set", () => {
  it("shows the entry only to a reader who may edit case sets, on feedback records and turn evidence", async () => {
    await open(feedbackUse, builtFeedback, `/ops/feedback?selected=${feedbackId}`, { create: true, change: false });
    await vi.waitFor(() => expect(document.querySelector(".feedback-dialog-detail")).not.toBeNull());
    await new Promise(resolve => setTimeout(resolve, 50));
    expect(buttonNamed(document, "Add to test cases")).toBeUndefined();
    unmount!();
    unmount = null;
    leaveFrame();

    const { root } = await open(turnUse, builtTurn, `/ops/turn?selected=${turnKey}`, { create: false, change: false });
    await vi.waitFor(() => expect(root.querySelector(".ops-turn-detail-stack")).not.toBeNull());
    await new Promise(resolve => setTimeout(resolve, 50));
    expect(buttonNamed(root, "Add to test cases")).toBeUndefined();
    unmount!();
    unmount = null;
    leaveFrame();

    const shown = await open(turnUse, builtTurn, `/ops/turn?selected=${turnKey}`, { create: false, change: true });
    await vi.waitFor(() => expect(buttonNamed(shown.root, "Add to test cases")).toBeDefined());
    buttonNamed(shown.root, "Add to test cases")!.click();
    await vi.waitFor(() => expect(addCaseDialog()).not.toBeNull());
    expect(textarea("Question").value).toBe(question);
    // Without the right to create, only an existing set can be chosen.
    expect(addCaseDialog()!.textContent).not.toContain("New set");
  });

  it("saves only with a judgment and appends the case after the set's last one", async () => {
    const writes: Array<{ operationId: string; call: PanelOperationCall }> = [];
    await open(feedbackUse, builtFeedback, `/ops/feedback?selected=${feedbackId}`, { create: false, change: true }, (operationId, call) => {
      writes.push({ operationId, call });
      return { kind: "success", data: { id: caseSet.primaryKey, name: caseSet.label, caseCount: 3 } };
    });
    await vi.waitFor(() => expect(buttonNamed(document, "Add to test cases")).toBeDefined());
    buttonNamed(document, "Add to test cases")!.click();
    await vi.waitFor(() => expect(addCaseDialog()).not.toBeNull());
    expect(textarea("Question").value).toBe(question);

    field("Test case set").querySelector<HTMLElement>(".el-select__wrapper")!.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    const option = await vi.waitFor(() => {
      const found = [...document.querySelectorAll<HTMLElement>(".el-select-dropdown__item")].find(item => item.textContent?.includes("Regression"));
      expect(found).toBeTruthy();
      return found!;
    });
    option.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    await vi.waitFor(() => expect(field("Test case set").textContent).toContain("2 cases"));

    const add = () => buttonNamed(addCaseDialog()!, "Add")!;
    expect(add().disabled).toBe(true);
    add().click();
    await nextTick();
    expect(writes).toEqual([]);

    await type("Judgment criteria", "Names the region with the highest growth");
    await vi.waitFor(() => expect(add().disabled).toBe(false));
    add().click();

    await vi.waitFor(() => expect(writes).toHaveLength(1));
    const [{ operationId, call }] = writes;
    expect(operationId).toBe("appendCase.save");
    expect(call.target).toEqual({ kind: "object", objectType: AUTOTEST_CASE_SET, primaryKey: caseSet.primaryKey });
    expect(call.input).toEqual({
      values: {
        cases: [null, null, {
          caseId: expect.stringMatching(/^case-[0-9a-f]{8}$/),
          question,
          judgment: "Names the region with the highest growth",
          expectedAnswer: "",
          expectedLogic: "",
        }],
      },
      submittedFields: ["/cases/2"],
    });
    await vi.waitFor(() => expect(document.body.textContent).toContain("Added to “Regression”."));
    expect(buttonNamed(document, "Open test case set")).toBeDefined();
  });
});
