import assert from "node:assert/strict";
import test from "node:test";
import {
  favoriteTargetGroupSchema, homeStateSchema, personalBoardPath, personalBoardPinInputSchema, personalBoardPreferencesSchema,
  personalBoardSavePanelInputSchema, personalBoardSummarySchema,
} from "./platform-home";

const session = "00000000-0000-4000-8000-000000000001";
const run = "00000000-0000-4000-8000-000000000002";
const artifact = "00000000-0000-4000-8000-000000000003";

test("board preferences keep only ordered panel IDs and a selection among them", () => {
  assert.ok(personalBoardPreferencesSchema.safeParse({ panelIds: ["a", "b"], selectedPanelId: "b" }).success);
  assert.ok(personalBoardPreferencesSchema.safeParse({ panelIds: [], selectedPanelId: null }).success);
  for (const invalid of [
    { panelIds: ["a", "a"] },
    { panelIds: ["a"], selectedPanelId: "b" },
    { panelIds: ["a"], titles: { a: "Copy of the name" } },
  ]) assert.equal(personalBoardPreferencesSchema.safeParse(invalid).success, false);
  assert.equal(personalBoardPath("board 1"), "/home?board=board%201");
});

test("a board summary takes its title from the panel and states scope, layout and availability", () => {
  const summary = {
    panelId: "board-1", name: "Sales", description: "", scope: "personal", layoutKind: "standard",
    groups: [{ id: "main", title: "" }], revision: 3, editable: true, available: true,
  };
  assert.ok(personalBoardSummarySchema.safeParse(summary).success);
  assert.equal(personalBoardSummarySchema.safeParse({ ...summary, scope: "shared" }).success, false);
  assert.equal(personalBoardSummarySchema.safeParse({ ...summary, title: "Sales" }).success, false);
});

test("pin takes one artifact reference and an unambiguous target, never code or a query", () => {
  const pin = { sessionId: session, runId: run, artifactId: artifact, kind: "chart" };
  assert.ok(personalBoardPinInputSchema.safeParse(pin).success);
  assert.ok(personalBoardPinInputSchema.safeParse({ ...pin, artifactId: undefined, artifactPath: "outputs/a.chart.json" }).success);
  assert.ok(personalBoardPinInputSchema.safeParse({ ...pin, boardPanelId: "board-1", groupId: "main", title: "Revenue" }).success);
  assert.ok(personalBoardPinInputSchema.safeParse({ ...pin, boardName: "New board" }).success);
  for (const invalid of [
    { ...pin, artifactPath: "outputs/a.chart.json" },
    { ...pin, artifactId: undefined },
    { ...pin, groupId: "main" },
    { ...pin, boardPanelId: "board-1", boardName: "New board" },
    { ...pin, kind: "file" },
    { ...pin, code: "SELECT 1" },
    { ...pin, metricId: "metric-1" },
  ]) assert.equal(personalBoardPinInputSchema.safeParse(invalid).success, false);
});

test("saving a personal board carries the reviewed revision and its personal projections", () => {
  const save = {
    panelId: "board-1", expectedRevision: 3,
    content: { html: "<div />" }, manifest: { state: {}, members: {} },
    projections: [{ id: "proj-1", expectedRevision: 0, definition: {
      name: "Rows", description: "", visibility: "private", componentId: "@ontomato/sdk:MetricTable",
      inputs: {}, outputs: {}, config: {}, data: {},
    } }],
  };
  assert.ok(personalBoardSavePanelInputSchema.safeParse(save).success);
  assert.equal(personalBoardSavePanelInputSchema.safeParse({ ...save, expectedRevision: 0 }).success, false);
  assert.equal(personalBoardSavePanelInputSchema.safeParse({ ...save, ownerId: "someone" }).success, false);
});

test("the retired dashboards leave the home state and favorite groups", () => {
  assert.equal(favoriteTargetGroupSchema.safeParse("dashboards").success, false);
  assert.equal(favoriteTargetGroupSchema.safeParse("dashboardCards").success, false);
  assert.equal("dashboardIds" in homeStateSchema.shape, false);
});
