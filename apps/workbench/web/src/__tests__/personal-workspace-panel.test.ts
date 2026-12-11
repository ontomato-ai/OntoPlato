import { afterEach, expect, it } from "vitest";
import { h } from "vue";
import { createMemoryHistory, createRouter, RouterView } from "vue-router";
import { appsSdkComponentCatalogEntrySchema } from "@ontomato/contracts/apps-sdk";
import { expandPanelAuthoringMember } from "@ontomato/contracts/panel-authoring-expansion";
import { panelAuthoringManifestSchema } from "@ontomato/contracts/panel-authoring";
import type { ProductPanelReadRequest } from "@ontomato/contracts/panel-host";
import { definePanel } from "@ontomato/contracts/panel-manifest";
import { platformObjectTypes } from "@ontomato/contracts/platform-object-types";
import { RESET_HOME_PANEL } from "@ontomato/contracts/platform-object-identifiers";
import { platformTypeTableEntrySchema } from "@ontomato/contracts/platform-type-table";
import type { ProductProjection } from "@ontomato/contracts/product-panels";
import { components } from "../../../../../packages/apps-sdk/src/catalogue";
import { useApplicationCatalog } from "../../../../../packages/platform-web/src/catalog";
import PanelApplicationRoute from "../../../../../packages/platform-web/src/pages/PanelApplicationRoute.vue";
import source from "../../../../../packages/builtin-panels/workspace/personal-workspace/panel.json";
import html from "../../../../../packages/builtin-panels/workspace/personal-workspace/panel.html?raw";
import module from "../../../../../packages/builtin-panels/workspace/personal-workspace/panel.mjs?raw";
import {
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

/*
 * The personal workspace's "Restore default workspace" button, mounted from the built-in panel's own sources: on a
 * custom home it runs `homeActions.resetHome`, an action with no target and no input, so the intent it prepares carries
 * exactly that call. The SDK's `run(input)` wraps the call itself; the panel gives it only the (empty) input.
 */

const use = panelUse("home", "home", "builtin-product-personal-workspace", "/home");

const objectTypes = Object.fromEntries(
  Object.entries(platformObjectTypes).map(([type, entry]) => [
    type,
    platformTypeTableEntrySchema.parse({
      ...entry,
      operations: entry.operations?.map((id) => ({
        id, kind: "action", effect: "write", batch: false, inputSchema: {}, target: { source: "none" },
      })),
    }),
  ]),
);
const catalogue = components.map((component) =>
  appsSdkComponentCatalogEntrySchema.parse({ ...component, ports: { props: [], events: [], slots: [] } }),
);
const projections = new Map<string, ProductProjection>();

const { members: authoring, ...manifest } = panelAuthoringManifestSchema.parse(source.manifest);
const members = Object.fromEntries(
  Object.entries(authoring).map(([memberName, definition]) => {
    if (!("component" in definition)) return [memberName, definition];
    const { projection, placement } = expandPanelAuthoringMember(memberName, definition, {
      state: manifest.state,
      typeTable: { objectTypes },
      components: catalogue,
    });
    projections.set(definition.id!, {
      ...projection,
      id: definition.id!,
      name: memberName,
      description: memberName,
      visibility: "platform",
      domainId: null,
      ownerId: null,
      editable: false,
      revision: 1,
      createdAt: "2026-12-10T00:00:00Z",
      updatedAt: "2026-12-10T00:00:00Z",
    });
    return [memberName, { ...placement, target: { projectionId: definition.id! } }];
  }),
);
const workspacePanel = {
  ...panelRecord(use.panelId, "Personal workspace", definePanel({ ...manifest, members })),
  visibility: "platform" as const,
  domainId: null,
  ownerId: null,
  editable: false as const,
  content: { html, module, messages: source.content.messages },
};

const INTENT = "00000000-0000-4000-8000-00000000e5e7";

type DataReadRequest = Extract<ProductPanelReadRequest, { dataName: string }>;

const cleanup: Array<() => void> = [];
afterEach(() => {
  while (cleanup.length) cleanup.pop()!();
  leaveFrame();
  useApplicationCatalog().applications.value = [];
});

async function openCustomHome() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: use.path, component: PanelApplicationRoute, props: { applicationId: "home", use } }],
  });
  const sent: Sent[] = installPlatform((request) => {
    const { path } = request;
    if (path === "/api/data-query/platform/applications/home/panel-uses")
      return Response.json({ data: { applicationId: "home", entry: { entryKey: "home", path: "/home", renderer: "home" }, panelUses: [use] } });
    if (path === "/api/platform/home/panel") return Response.json({ panel: null });
    if (path === `/api/product-panels/${workspacePanel.id}`) return panelAnswer(workspacePanel, request);
    if (path === `/api/product-panels/${workspacePanel.id}/snapshot`)
      return panelSnapshot(workspacePanel, Object.fromEntries(projections), request);
    if (path.startsWith("/api/product-projections/")) {
      const projection = projections.get(path.split("/").at(-1)!);
      return projection ? Response.json({ projection }) : nothingAt(request);
    }
    if (path === "/api/product-panels/read") {
      const body = request.body as ProductPanelReadRequest;
      if ("operations" in body) {
        if (body.memberPath[0]?.member !== "homeActions") return Response.json({ status: "ready", value: {} });
        return Response.json({
          status: "ready",
          value: {
            resetHome: { kind: "action", handlerRef: RESET_HOME_PANEL, effect: "write", batch: false, label: "Restore default personal workspace", target: { source: "none" }, inputSchema: {}, resultSchema: {} },
          },
        });
      }
      if ((body as DataReadRequest).memberPath[0]?.member === "homeStatus") {
        return Response.json({
          status: "ready",
          value: { primaryKey: "my-copy", className: "platform:ProductPanel", label: "My workspace", fields: {}, outputs: { isCustomHome: true, panelId: "my-copy", unavailable: false } },
        });
      }
      return Response.json({ status: "empty" });
    }
    const preparation = { intentId: INTENT, operationId: "homeActions.resetHome", label: "Restore", confirmation: { kind: "none" } };
    if (path === "/api/panel-operations/intents") return Response.json(preparation);
    if (request.method === "GET" && path === `/api/panel-operation-intents/${INTENT}`) return Response.json(preparation);
    if (path === `/api/panel-operations/intents/${INTENT}/dispatch`)
      return Response.json({ kind: "dispatched", intentId: INTENT, outcome: { kind: "success", data: { homePanelId: null }, affected: { objects: [], objectTypes: ["platform:ProductPanel"] } } });
    return nothingAt(request);
  }, router);
  useApplicationCatalog().applications.value = [{
    id: "home", kind: "native", entry: { entryKey: "home", path: "/home", renderer: "home", home: "/home" }, panelUses: [use],
  } as never];
  await router.push(use.path);
  const { app, element } = mountPlatformPage(() => h(RouterView), router);
  cleanup.push(() => app.unmount());
  return { sent, element };
}

async function until<T>(read: () => T | null | undefined, what: string): Promise<T> {
  for (let attempt = 0; attempt < 200; attempt += 1) {
    const found = read();
    if (found) return found;
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  throw new Error(`Timed out waiting for ${what}`);
}

it("restores the default workspace on a custom home with an empty reset call", async () => {
  const { sent, element } = await openCustomHome();
  const button = await until(
    () => element.querySelector<HTMLButtonElement>("[data-testid='restore-default-workspace-btn']"),
    "the restore button",
  );
  button.click();
  const intent = await until(
    () => sent.find((request) => request.method === "POST" && request.path === "/api/panel-operations/intents"),
    "the reset intent",
  );
  expect(intent.body).toMatchObject({ applicationId: "home", useId: "home", operationId: "homeActions.resetHome" });
  expect((intent.body as { call: unknown }).call).toEqual({ target: null, input: {} });
  await until(() => document.body.textContent?.includes("Default personal workspace restored."), "the success notice");
  expect(sent.filter((request) => request.path === `/api/panel-operations/intents/${INTENT}/dispatch`)).toHaveLength(1);
});
