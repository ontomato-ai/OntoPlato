import { productProjectionSchema } from "@ontomato/contracts/product-panels";
import { afterEach, expect, it } from "vitest";
import { h } from "vue";
import { createMemoryHistory, createRouter, RouterView } from "vue-router";
import { appsSdkComponentCatalogEntrySchema } from "@ontomato/contracts/apps-sdk";
import { expandPanelAuthoringMember } from "@ontomato/contracts/panel-authoring-expansion";
import { panelAuthoringManifestSchema } from "@ontomato/contracts/panel-authoring";
import type { ProductPanelReadRequest } from "@ontomato/contracts/panel-host";
import { definePanel } from "@ontomato/contracts/panel-manifest";
import { platformObjectTypes } from "@ontomato/contracts/platform-object-types";
import { REMOVE_FAVORITE, RESET_HOME_PANEL } from "@ontomato/contracts/platform-object-identifiers";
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
        id,
        kind: "action",
        effect: "write",
        batch: false,
        inputSchema: {},
        target: id === RESET_HOME_PANEL ? { source: "none" } : { source: "input", input: "target" },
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
    projections.set(definition.id!, productProjectionSchema.parse({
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
    }));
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

async function openCustomHome(options?: {
  pinnedObjectRows?: unknown[];
  onRemoveFavorite?: (body: unknown) => void;
}) {
  let pinnedRows = options?.pinnedObjectRows ? [...options.pinnedObjectRows] : null;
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
        if (body.memberPath[0]?.member === "homeActions") {
          return Response.json({
            status: "ready",
            value: {
              resetHome: { kind: "action", handlerRef: RESET_HOME_PANEL, effect: "write", batch: false, label: "Restore default personal workspace", target: { source: "none" }, inputSchema: {}, resultSchema: {} },
            },
          });
        }
        if (body.memberPath[0]?.member === "pinnedObjects") {
          return Response.json({
            status: "ready",
            value: {
              unfavorite: { kind: "action", handlerRef: REMOVE_FAVORITE, effect: "write", batch: false, label: "Remove", target: { source: "row" }, inputSchema: {}, resultSchema: {} },
            },
          });
        }
        return Response.json({ status: "ready", value: {} });
      }
      if ((body as DataReadRequest).memberPath[0]?.member === "homeStatus") {
        return Response.json({
          status: "ready",
          value: { primaryKey: "my-copy", className: "platform:ProductPanel", label: "My workspace", fields: {}, outputs: { isCustomHome: true, panelId: "my-copy", unavailable: false } },
        });
      }
      if ((body as DataReadRequest).memberPath[0]?.member === "pinnedObjects" && pinnedRows) {
        return Response.json(pinnedRows.length > 0 ? { status: "ready", value: pinnedRows } : { status: "empty" });
      }
      return Response.json({ status: "empty" });
    }
    const preparation = { intentId: INTENT, operationId: "homeActions.resetHome", label: "Restore", confirmation: { kind: "none" } };
    if (path === "/api/panel-operations/intents") {
      const body = request.body as { operationId?: string; call?: { target?: { primaryKey?: string } } };
      if (body.operationId === "pinnedObjects.unfavorite") {
        options?.onRemoveFavorite?.(body);
        if (pinnedRows && body.call?.target?.primaryKey) {
          const targetKey = body.call.target.primaryKey;
          pinnedRows = pinnedRows.filter((row) => (row as { primaryKey?: string }).primaryKey !== targetKey);
        }
        return Response.json({ intentId: INTENT, operationId: body.operationId, label: "Remove", confirmation: { kind: "none" } });
      }
      return Response.json(preparation);
    }
    if (request.method === "GET" && path === `/api/panel-operation-intents/${INTENT}`) return Response.json(preparation);
    if (path === `/api/panel-operations/intents/${INTENT}/dispatch`) {
      const lastIntent = [...sent].reverse().find((req) => req.path === "/api/panel-operations/intents")?.body as { operationId?: string } | undefined;
      if (lastIntent?.operationId === "pinnedObjects.unfavorite") {
        return Response.json({
          kind: "dispatched",
          intentId: INTENT,
          outcome: { kind: "success", data: { favorited: false }, affected: { objects: [], objectTypes: ["platform:Favorite"] } },
        });
      }
      return Response.json({ kind: "dispatched", intentId: INTENT, outcome: { kind: "success", data: { homePanelId: null }, affected: { objects: [], objectTypes: ["platform:ProductPanel"] } } });
    }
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

it("renders healthy, 403/404 unavailable (by primaryKey and removable), and per-row error favorites together", async () => {
  const removedTargets: unknown[] = [];
  const { element } = await openCustomHome({
    pinnedObjectRows: [
      {
        className: "Customer",
        primaryKey: "cust-ok",
        label: "Acme Corp",
        subtitle: "Customer",
        fields: { className: "Customer", primaryKey: "cust-ok", title: "Acme Corp", favorite: true, canMoveUp: false, canMoveDown: true, unavailable: false },
        outputs: { openPath: "/home/object-detail?selected=Customer~cust-ok", favorited: true, canMoveUp: false, canMoveDown: true, unavailable: false },
      },
      {
        className: "Order",
        primaryKey: "ord-deleted-404",
        label: "ord-deleted-404",
        subtitle: "Order",
        fields: { className: "Order", primaryKey: "ord-deleted-404", title: "ord-deleted-404", status: "Unavailable", favorite: true, canMoveUp: true, canMoveDown: true, unavailable: true },
        tones: { status: "warning" },
        outputs: { openPath: "", favorited: true, canMoveUp: true, canMoveDown: true, unavailable: true },
      },
      {
        className: "Invoice",
        primaryKey: "inv-500",
        label: "",
        subtitle: "Invoice",
        fields: { className: "Invoice", primaryKey: "inv-500", favorite: true, canMoveUp: true, canMoveDown: false, unavailable: false },
        outputs: { openPath: "", favorited: true, canMoveUp: true, canMoveDown: false, unavailable: false },
        error: { code: "CUSTOMER_OBJECT_READ_FAILED", correlationId: "req-fav-500", detail: "HTTP 500: upstream query timeout" },
      },
    ],
    onRemoveFavorite: (body) => removedTargets.push(body),
  });

  const rows = await until(() => {
    const found = element.querySelectorAll<HTMLLIElement>(".sdk-object-list-row");
    return found.length === 3 ? found : null;
  }, "three pinned object rows");

  // Row 0: healthy object displays normally with Ask agent action
  expect(rows[0]!.textContent).toContain("Acme Corp");
  expect(rows[0]!.querySelector("[data-error-display]")).toBeNull();
  expect(rows[0]!.querySelector('[data-local-action="askObject"]')).toBeTruthy();

  // Row 1: 403/404 unavailable shows primaryKey + Unavailable badge and direct Remove button
  expect(rows[1]!.textContent).toContain("ord-deleted-404");
  expect(rows[1]!.textContent).toContain("Unavailable");
  expect(rows[1]!.querySelector("[data-error-display]")).toBeNull();
  expect(rows[1]!.querySelector('[data-local-action="askObject"]')).toBeNull();
  const removeUnavailableBtn = rows[1]!.querySelector<HTMLButtonElement>('[data-operation="unfavorite"]');
  expect(removeUnavailableBtn).toBeTruthy();

  // Row 2: 500/timeout error renders shared ErrorDisplay inside only that row (not swallowed into primaryKey)
  const rowErrorDisplay = rows[2]!.querySelector<HTMLElement>("[data-error-display]");
  expect(rowErrorDisplay).toBeTruthy();
  expect(rowErrorDisplay!.dataset.errorCode).toBe("CUSTOMER_OBJECT_READ_FAILED");
  expect(rowErrorDisplay!.dataset.errorTier).toBe("fallback");
  expect(rowErrorDisplay!.textContent).not.toContain("CUSTOMER_OBJECT_READ_FAILED");
  expect(rowErrorDisplay!.textContent).not.toContain("req-fav-500");
  expect(rowErrorDisplay!.textContent).not.toContain("HTTP 500: upstream query timeout");
  const detailsToggle = rowErrorDisplay!.querySelector<HTMLButtonElement>("[data-error-details-toggle]");
  expect(detailsToggle).toBeTruthy();
  detailsToggle!.click();
  await until(() => rowErrorDisplay!.querySelector("[data-error-detail-body]")?.textContent?.includes("HTTP 500: upstream query timeout"), "expanded technical details");
  expect(rowErrorDisplay!.textContent).toContain("CUSTOMER_OBJECT_READ_FAILED");
  expect(rowErrorDisplay!.textContent).toContain("req-fav-500");
  expect(rows[2]!.querySelector('[data-operation="unfavorite"]')).toBeTruthy();

  // Removing the 403/404 unavailable item dispatches favorites.remove with its real identity
  removeUnavailableBtn!.click();
  await until(() => removedTargets.length === 1, "unfavorite intent for unavailable item");
  expect(removedTargets[0]).toMatchObject({
    operationId: "pinnedObjects.unfavorite",
    call: { target: { kind: "object", objectType: "Order", primaryKey: "ord-deleted-404" } },
  });
});
