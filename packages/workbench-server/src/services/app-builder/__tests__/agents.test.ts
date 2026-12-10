import { beforeEach, expect, it, vi } from "vitest";
import type { AgentRow } from "../../assistant/store";

const mocks = vi.hoisted(() => ({
  appBuilder: vi.fn(),
  validate: vi.fn(),
  upsertStoredProduct: vi.fn(),
}));

vi.mock("../../../infrastructure/product-storage-client", () => ({
  upsertStoredProduct: mocks.upsertStoredProduct,
}));
vi.mock("../../assistant/store", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../assistant/store")>();
  return {
    ...actual,
    assistantStore: { appBuilder: mocks.appBuilder },
  };
});
vi.mock("../../../platform/agent-runtime/model-selection", () => ({ validateModelSelection: mocks.validate }));

import { saveBuilderModel } from "../agents";
import { isAppBuilderKind } from "../definition";

function builderRow(id: string): AgentRow {
  return {
    id,
    domain_id: "d",
    owner_id: null,
    revision: 3,
    kind: "app-builder",
    name: "App Builder",
    description: "",
    icon: null,
    enabled: true,
    system_prompt: null,
    engine: "pi",
    model_selection: { modelId: null },
    skills: [],
    class_names: [],
    enabled_mcp_service_ids: [],
    delegation_targets: [],
    sort_order: 3,
    application_id: "app-builder",
    execution_user_id: null,
    model_reference_migrated: true,
  };
}

beforeEach(() => {
  vi.resetAllMocks();
});

it("matches only the single domain app-builder kind", () => {
  expect(isAppBuilderKind("app-builder")).toBe(true);
  expect(isAppBuilderKind("app-builder:variant")).toBe(false);
  expect(isAppBuilderKind("app-builder-unrelated")).toBe(false);
});

it("does not configure an ordinary agent through builder administration", async () => {
  mocks.appBuilder.mockResolvedValue(builderRow("builder"));
  await expect(saveBuilderModel({ domainId: "d", userId: "u" }, "agent", { modelId: null })).rejects.toMatchObject({ status: 404 });
  expect(mocks.upsertStoredProduct).not.toHaveBeenCalled();
});

it("validates the model in the selected domain before persisting the domain builder to Java storage", async () => {
  mocks.appBuilder.mockResolvedValue(builderRow("agent"));
  await saveBuilderModel({ domainId: "d", userId: "u" }, "agent", { modelId: "provider/model" });
  expect(mocks.validate).toHaveBeenCalledWith("d", { modelId: "provider/model" });
  expect(mocks.upsertStoredProduct).toHaveBeenCalledWith(expect.objectContaining({
    domainId: "d",
    kind: "AGENT",
    id: "agent",
    ownerId: null,
    expectedRevision: 3,
    definition: expect.objectContaining({
      kind: "app-builder",
      modelSelection: { modelId: "provider/model" },
      modelReferenceMigrated: true,
    }),
    references: [],
  }));
});
