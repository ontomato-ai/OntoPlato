import { productProjectionSchema } from "@ontomato/contracts/product-panels";
import { afterEach, expect, it, vi } from "vitest";
import { h, nextTick } from "vue";
import { createMemoryHistory, createRouter, RouterView } from "vue-router";
import { appsSdkComponentCatalogEntrySchema } from "@ontomato/contracts/apps-sdk";
import { expandPanelAuthoringMember } from "@ontomato/contracts/panel-authoring-expansion";
import { panelAuthoringManifestSchema } from "@ontomato/contracts/panel-authoring";
import { definePanel, type PanelOperationCall } from "@ontomato/contracts/panel-manifest";
import type { ProductPanelReadRequest } from "@ontomato/contracts/panel-host";
import { currentPanelRecordSchema, type ProductProjection } from "@ontomato/contracts/product-panels";
import {
  ADD_AUTOTEST_CASE,
  AUTOTEST_CASE_SET,
  BUILD_TURN_EVIDENCE,
  CREATE_AUTOTEST_CASE_SET,
  DOWNLOAD_TURN_EVIDENCE,
  EXPORT_FEEDBACK,
  TURN_EVIDENCE,
  platformObjectTypes,
} from "@ontomato/contracts/platform-object-types";
import { platformTypeTableEntrySchema } from "@ontomato/contracts/platform-type-table";
import { components } from "../../../../../packages/apps-sdk/src/catalogue";
import { useApplicationCatalog } from "../../../../../packages/platform-web/src/catalog";
import PanelApplicationRoute from "../../../../../packages/platform-web/src/pages/PanelApplicationRoute.vue";
import turnSource from "../../../../../packages/builtin-panels/ops/ops-turn-evidence/panel.json";
import turnHtml from "../../../../../packages/builtin-panels/ops/ops-turn-evidence/panel.html?raw";
import turnModule from "../../../../../packages/builtin-panels/ops/ops-turn-evidence/panel.mjs?raw";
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
const turnUse = panelUse("ops-turn-evidence", "ops-turn-evidence", "builtin-product-ops-turn-evidence", "/ops/turn");
const uses = [turnUse];
const SAVE_CASE_SET = `${AUTOTEST_CASE_SET}.save`;
const TARGETLESS = new Set([CREATE_AUTOTEST_CASE_SET, ADD_AUTOTEST_CASE, EXPORT_FEEDBACK, BUILD_TURN_EVIDENCE]);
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
  appsSdkComponentCatalogEntrySchema.parse({
    ...component,
    ...(component.componentId === "OperationButton"
      ? { config: [{ name: "operation", type: "string", required: true, description: "Operation local name" }] }
      : {}),
    ports: { props: [], events: [], slots: [] },
  }),
);

function buildPanel(panelId: string, source: typeof turnSource, html: string, module: string) {
  const { members: authoring, ...manifest } = panelAuthoringManifestSchema.parse(source.manifest);
  const projections = new Map<string, ProductProjection>();
  const members = Object.fromEntries(
    Object.entries(authoring).map(([memberName, definition]) => {
      if (!("component" in definition)) throw new Error(`Expected authored projection for ${memberName}`);
      const { projection, placement } = expandPanelAuthoringMember(memberName, definition, {
        state: manifest.state, typeTable: { objectTypes }, components: catalogue,
      });
      projections.set(definition.id!, productProjectionSchema.parse({
        ...projection, id: definition.id!, name: memberName, description: memberName, visibility: "platform",
        domainId: null, ownerId: null, editable: false, revision: 1,
        createdAt: "2026-12-10T00:00:00Z", updatedAt: "2026-12-10T00:00:00Z",
      }));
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

const builtTurn = buildPanel(turnUse.panelId, turnSource, turnHtml, turnModule);

const turnKey = "turn.threadA.1";
const question = "Which region grew most last quarter?";

/** What the case set owner admits: adding a case, its input asked for in the platform's dialog. */
const addCase = {
  kind: "action", handlerRef: ADD_AUTOTEST_CASE, label: "Add to test cases", effect: "write", target: { source: "none" },
  inputSchema: {
    type: "object",
    properties: {
      question: { type: "string", title: "Question", format: "textarea", minLength: 1 },
      judgment: { type: "string", title: "Judgment criteria", format: "textarea", minLength: 1 },
    },
    required: ["question", "judgment"],
    additionalProperties: false,
  },
  resultSchema: {}, batch: false,
};

function answerRead(req: ProductPanelReadRequest) {
  const member = req.memberPath.at(-1)!.member;
  if ("operations" in req) return Response.json({ status: "ready", value: member === "addCase" ? { addCase } : {} });
  if (member === "turns")
    return Response.json({ status: "ready", value: [{ className: TURN_EVIDENCE, primaryKey: turnKey, label: question, fields: { turnKey } }] });
  if (member === "detailHeader")
    return Response.json({ status: "ready", value: {
      className: TURN_EVIDENCE, primaryKey: turnKey, label: question, fields: { turnKey, status: "ready", hasEvidence: true },
      outputs: { status: "ready", kept: false, hasEvidence: true, question },
    } });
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

it("starts the add-to-test-cases dialog from the turn's question and submits what the reader changed it to", async () => {
  const writes: PanelOperationCall[] = [];
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{
      path: "/",
      component: { render: () => h(RouterView) },
      children: [{ path: turnUse.path, component: PanelApplicationRoute, props: { applicationId: appId } }],
    }],
  });
  const intents = humanIntents((_operationId, call) => {
    writes.push(call);
    return { kind: "success", message: "Added to “Regression”.", data: {} };
  }, { source: "input", input: "target" }, { admitted: member => (member === "addCase" ? { addCase } : {}) });
  installPlatform(async (sent: Sent) => {
    const handled = intents(sent);
    if (handled) return handled;
    if (sent.path === "/api/product-panels/application-entry") {
      return Response.json({
        applicationId: appId, use: turnUse, allowStandalone: false, frame: null, content: null,
        menu: { singleEntry: false, groups: [], panelUses: uses },
      });
    }
    if (sent.path === `/api/data-query/platform/applications/${appId}/panel-uses`)
      return Response.json({ data: { applicationId: appId, entry: { path: turnUse.path, renderer: "operations" }, panelUses: uses } });
    if (sent.path === `/api/product-panels/${turnUse.panelId}`) return panelAnswer(builtTurn.panel, sent);
    if (sent.path === `/api/product-panels/${turnUse.panelId}/snapshot`)
      return panelSnapshot(builtTurn.panel, Object.fromEntries(builtTurn.projections), sent);
    if (sent.path.startsWith("/api/product-projections/")) {
      const projection = builtTurn.projections.get(decodeURIComponent(sent.path.slice("/api/product-projections/".length)));
      if (projection) return Response.json({ projection });
    }
    if (sent.path === "/api/product-panels/read") return answerRead(sent.body as ProductPanelReadRequest);
    if (sent.path === "/api/product-panels/read-batch") {
      const { reads } = sent.body as { reads: ProductPanelReadRequest[] };
      return Response.json({ results: await Promise.all(reads.map(req => answerRead(req).json())) });
    }
    if (sent.path === "/api/product-panels/page-skill")
      return Response.json({ pageKey: turnUse.pageKey, applicationId: appId, useId: turnUse.id, panelId: turnUse.panelId, skills: [] });
    return nothingAt(sent);
  }, router);
  useApplicationCatalog().applications.value = [{
    id: appId, kind: "native", rail: "bottom", category: "admin", sort: 30,
    entry: { path: turnUse.path, renderer: "operations" }, scheduleAdapter: null, releaseId: null,
    names: { en: "Quality diagnosis" }, descriptions: {}, icon: "activity", panelUses: uses,
  }];
  await router.push(`${turnUse.path}?selected=${turnKey}`);
  await router.isReady();
  const mounted = mountPlatformPage(() => h(RouterView), router);
  unmount = () => {
    mounted.app.unmount();
    mounted.element.remove();
  };

  const button = await vi.waitFor(() => {
    const found = [...mounted.element.querySelectorAll<HTMLButtonElement>(".sdk-operation-button button")]
      .find(item => item.textContent?.trim() === "Add to test cases");
    if (!found || found.disabled) throw new Error("Add to test cases is not ready");
    return found;
  });
  button.click();
  const dialog = await vi.waitFor(() => {
    const found = document.querySelector<HTMLElement>(".sdk-operation-input-dialog");
    if (!found) throw new Error("The input dialog is not open");
    return found;
  });
  const field = (name: string) => dialog.querySelector<HTMLTextAreaElement>(`[data-input-field="${name}"] textarea`)!;
  await vi.waitFor(() => expect(field("question").value).toBe(question));

  const type = async (name: string, value: string) => {
    field(name).value = value;
    field(name).dispatchEvent(new Event("input"));
    await nextTick();
  };
  await type("question", "Which region grew most last year?");
  await type("judgment", "Names the region with the highest growth");
  [...dialog.querySelectorAll<HTMLButtonElement>(".sdk-operation-input-footer button")]
    .find(item => item.textContent?.trim() === "Confirm")!.click();

  await vi.waitFor(() => expect(writes).toEqual([{
    target: null,
    input: { question: "Which region grew most last year?", judgment: "Names the region with the highest growth" },
  }]));
});
