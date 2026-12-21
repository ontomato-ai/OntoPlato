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
import { PERSONAL_BOARD, REMOVE_FAVORITE } from "@ontomato/contracts/platform-object-identifiers";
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
 * The personal workspace at `/home`, mounted from the built-in panel's own sources: the reader's personal boards, an
 * overview that says how boards are made, and the board tab actions. The portal blocks it once carried (inline ask
 * composer, favorite apps, recent conversations, recent visits) and the per-reader home replacement are gone.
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
        // Every personal board operation takes its input only, never a target object.
        target: type === PERSONAL_BOARD ? { source: "none" } : { source: "input", input: "target" },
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

interface BoardOptions {
  rows: unknown[];
  /** Answers a board operation's dispatch; `undefined` keeps the default success. */
  dispatch?: (operationId: string) => Response | undefined;
}

const boardOperation = (handlerRef: string, label: string) => ({
  kind: "action", handlerRef, effect: "write", batch: false, label, target: { source: "none" }, inputSchema: {}, resultSchema: {},
});

async function openHome(options?: {
  pinnedObjectRows?: unknown[];
  onRemoveFavorite?: (body: unknown) => void;
  boards?: BoardOptions;
  path?: string;
}) {
  let pinnedRows = options?.pinnedObjectRows ? [...options.pinnedObjectRows] : null;
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: use.path, component: PanelApplicationRoute, props: { applicationId: "home", use } },
      { path: "/agents/chat", component: { render: () => null } },
    ],
  });
  const sent: Sent[] = installPlatform((request) => {
    const { path } = request;
    if (path === "/api/data-query/platform/applications/home/panel-uses")
      return Response.json({ data: { applicationId: "home", entry: { entryKey: "home", path: "/home", renderer: "home" }, panelUses: [use] } });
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
        if (body.memberPath[0]?.member === "boardTabs") {
          return Response.json({
            status: "ready",
            value: {
              rename: boardOperation("personalBoards.rename", "Rename"),
              detach: boardOperation("personalBoards.detach", "Remove from tabs"),
              remove: boardOperation("personalBoards.delete", "Delete board"),
            },
          });
        }
        if (body.memberPath[0]?.member === "boardActions") {
          return Response.json({
            status: "ready",
            value: {
              create: boardOperation("personalBoards.create", "Create"),
              attach: boardOperation("personalBoards.attach", "Attach"),
              promoteToApp: boardOperation("personalBoards.promoteToApp", "Promote"),
              savePanel: boardOperation("personalBoards.savePanel", "Save"),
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
      if ((body as DataReadRequest).memberPath[0]?.member === "boardTabs" && options?.boards) {
        return Response.json(options.boards.rows.length ? { status: "ready", value: options.boards.rows } : { status: "empty" });
      }
      if ((body as DataReadRequest).memberPath[0]?.member === "pinnedObjects" && pinnedRows) {
        return Response.json(pinnedRows.length > 0 ? { status: "ready", value: pinnedRows } : { status: "empty" });
      }
      return Response.json({ status: "empty" });
    }
    const preparation = { intentId: INTENT, operationId: "boardActions.create", label: "Create", confirmation: { kind: "none" } };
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
      if (body.operationId && body.operationId !== preparation.operationId) {
        return Response.json({ intentId: INTENT, operationId: body.operationId, label: body.operationId, confirmation: { kind: "none" } });
      }
      return Response.json(preparation);
    }
    if (request.method === "GET" && path === `/api/panel-operation-intents/${INTENT}`) return Response.json(preparation);
    if (path === `/api/panel-operations/intents/${INTENT}/dispatch`) {
      const lastIntent = [...sent].reverse().find((req) => req.path === "/api/panel-operations/intents")?.body as { operationId?: string } | undefined;
      const boardAnswer = lastIntent?.operationId ? options?.boards?.dispatch?.(lastIntent.operationId) : undefined;
      if (boardAnswer) return boardAnswer;
      if (lastIntent?.operationId === "pinnedObjects.unfavorite") {
        return Response.json({
          kind: "dispatched",
          intentId: INTENT,
          outcome: { kind: "success", data: { favorited: false }, affected: { objects: [], objectTypes: ["platform:Favorite"] } },
        });
      }
      return Response.json({ kind: "dispatched", intentId: INTENT, outcome: { kind: "success", data: {}, affected: { objects: [], objectTypes: [PERSONAL_BOARD] } } });
    }
    return nothingAt(request);
  }, router);
  useApplicationCatalog().applications.value = [
    { id: "home", kind: "native", entry: { entryKey: "home", path: "/home", renderer: "home", home: "/home" }, panelUses: [use] },
    // The workbench conversation an explicit "Edit with an agent" opens.
    { id: "agents", kind: "native", entry: { entryKey: "agents", path: "/agents/chat", renderer: "agents" }, entryPaths: ["/agents/chat"] },
  ] as never;
  await router.push(options?.path ?? use.path);
  const { app, element } = mountPlatformPage(() => h(RouterView), router);
  cleanup.push(() => app.unmount());
  return { sent, element, router };
}

async function until<T>(read: () => T | null | undefined, what: string): Promise<T> {
  for (let attempt = 0; attempt < 200; attempt += 1) {
    const found = read();
    if (found) return found;
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  throw new Error(`Timed out waiting for ${what}`);
}

it("is the reader's personal boards: an overview of how boards are made, and no portal blocks or home replacement", async () => {
  const { sent, element } = await openHome();
  const intro = await until(() => element.querySelector<HTMLElement>("[data-testid='personal-board-intro']"), "the board overview");
  expect(intro.textContent).toContain(source.content.messages.en["overview.title"]);
  expect(intro.querySelector("[data-testid='personal-board-intro-new']")).not.toBeNull();
  expect(intro.querySelector("[data-testid='personal-board-intro-attach']")).not.toBeNull();
  await until(() => element.querySelector("[data-testid='personal-board-bar']"), "the board bar");
  expect(element.querySelector("[data-testid='restore-default-workspace-btn']")).toBeNull();
  expect(element.querySelector(".shell-composer, .sdk-conversation-entry-inline")).toBeNull();

  const retired = ["askInline", "favoriteApps", "pinnedSessions", "recentConversations", "recentVisits", "homeStatus", "homeActions", "editBoardWithAgent"];
  expect(Object.keys(source.manifest.members).filter((member) => retired.includes(member))).toEqual([]);
  await until(() => sent.some((request) => request.path === "/api/product-panels/read") ? true : null, "the panel's reads");
  const readMembers = sent
    .filter((request) => request.path === "/api/product-panels/read")
    .map((request) => (request.body as DataReadRequest).memberPath?.[0]?.member);
  expect(readMembers.filter((member) => member && retired.includes(member))).toEqual([]);
  expect(sent.some((request) => request.path === "/api/platform/home/panel")).toBe(false);
});

it("renders healthy, 403/404 unavailable (by primaryKey and removable), and per-row error favorites together", async () => {
  const removedTargets: unknown[] = [];
  const { element } = await openHome({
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

const board = (panelId: string, name: string, fields: Record<string, unknown>) => ({
  className: PERSONAL_BOARD, primaryKey: panelId, label: name,
  fields: { name, revision: 3, scope: "personal", layoutKind: "standard", editable: true, available: true, ...fields },
  outputs: {},
});

const boardRows = [
  board("board-mine", "Weekly sales", {}),
  board("board-team", "Team board", { scope: "domain", editable: false, layoutKind: "custom" }),
];

/** Opens a board tab's "more" menu and answers the labels of that menu alone. */
async function openTabMenu(element: HTMLElement, name: string) {
  const tab = await until(
    () => [...element.querySelectorAll<HTMLElement>(".sdk-object-list-tab")].find((item) => item.textContent?.includes(name)),
    `the '${name}' tab`,
  );
  const trigger = await until(() => tab.querySelector<HTMLElement>(".sdk-object-list-tab-actions button"), `the '${name}' tab menu`);
  trigger.click();
  const menuId = trigger.getAttribute("aria-controls");
  const items = () => [...(document.getElementById(menuId ?? "")?.querySelectorAll<HTMLElement>(".el-dropdown-menu__item, [role='menuitem']") ?? [])];
  await until(() => (items().length ? true : null), `the '${name}' menu items`);
  return { items, labels: () => items().map((item) => item.textContent?.trim() ?? "") };
}

it("shows Overview first, then each personal board tab by its panel name, and opens a tab at /home?board=", async () => {
  const { element, router } = await openHome({ boards: { rows: boardRows } });
  const bar = await until(() => element.querySelector<HTMLElement>("[data-testid='personal-board-bar']"), "the board bar");
  await until(() => element.querySelectorAll(".sdk-object-list-tab").length === 2 ? true : null, "two board tabs");
  const overview = bar.querySelector<HTMLButtonElement>("[data-testid='personal-board-overview']")!;
  expect(overview.classList.contains("is-active")).toBe(true);
  expect([...element.querySelectorAll(".sdk-object-list-tab-label")].map((label) => label.textContent?.trim())).toEqual(["Weekly sales", "Team board"]);
  expect(element.querySelector("[data-testid='personal-board-body']")).toBeNull();

  element.querySelectorAll<HTMLElement>(".sdk-object-list-tab")[0]!.click();
  await until(() => (router.currentRoute.value.query.board === "board-mine" ? true : null), "the board in the address");
  await until(() => element.querySelector("[data-testid='personal-board-body']"), "the open board");
  expect(overview.classList.contains("is-active")).toBe(false);

  overview.click();
  await until(() => (router.currentRoute.value.query.board === undefined ? true : null), "the overview address");
  await until(() => (element.querySelector("[data-testid='personal-board-body']") ? null : true), "the overview again");
});

it("keeps 'remove from tabs' and 'delete board' apart: delete only on the reader's own personal board", async () => {
  const { element } = await openHome({ boards: { rows: boardRows } });
  const own = await openTabMenu(element, "Weekly sales");
  expect(own.labels()).toEqual(["Edit with an agent", "Rename", "Turn into an application", "Remove from tabs (keep the panel)", "Delete board permanently"]);
  document.body.click();

  const shared = await openTabMenu(element, "Team board");
  expect(shared.labels()).toEqual(["Remove from tabs (keep the panel)"]);
});

it("lists the personal dependencies that block turning a board into an application", async () => {
  const { element, sent } = await openHome({
    boards: {
      rows: boardRows,
      dispatch: (operationId) => operationId === "boardActions.promoteToApp"
        ? Response.json({
          code: "PERSONAL_DEPENDENCIES_BLOCK_PROMOTION",
          dependencies: [
            { kind: "METRIC", id: "metric-1", name: "My gross margin" },
            { kind: "PROJECTION", id: "projection-9", name: "Margin trend" },
          ],
        }, { status: 409 })
        : undefined,
    },
  });
  const menu = await openTabMenu(element, "Weekly sales");
  menu.items().find((item) => item.textContent?.includes("Turn into an application"))!.click();
  const confirm = await until(() => document.querySelector<HTMLButtonElement>("[data-testid='personal-board-promote-confirm']"), "the promote dialog");
  confirm.click();
  const intent = await until(
    () => sent.find((request) => request.path === "/api/panel-operations/intents" && (request.body as { operationId?: string }).operationId === "boardActions.promoteToApp"),
    "the promote intent",
  );
  // Only the board travels; the name stays the owner's default when the reader leaves it empty.
  expect((intent.body as { call: unknown }).call).toEqual({ target: null, input: { panelId: "board-mine" } });
  const blockers = await until(() => document.querySelector<HTMLElement>("[data-testid='personal-board-promote-blockers']"), "the blocking dependencies");
  expect(blockers.textContent).toContain("Personal metric");
  expect(blockers.textContent).toContain("My gross margin");
  expect(blockers.textContent).toContain("Projection");
  expect(blockers.textContent).toContain("Margin trend");
});

it("opens the workbench conversation with exactly the chosen board bound when the reader picks Edit with an agent", async () => {
  const { element, router } = await openHome({ boards: { rows: boardRows } });
  const menu = await openTabMenu(element, "Weekly sales");
  menu.items().find((item) => item.textContent?.includes("Edit with an agent"))!.click();
  await until(() => (router.currentRoute.value.path === "/agents/chat" ? true : null), "the workbench conversation");
  expect(router.currentRoute.value.query).toEqual({
    editBoard: "board-mine",
    editBoardPrefill: source.content.messages.en["board.aiEditPrefill"],
  });
});
