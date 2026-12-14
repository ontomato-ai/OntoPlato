import { mkdtemp, mkdir, rm, symlink, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { isApplicationPanelUse, isFrameConversationEntry } from "@ontomato/contracts/product-panels";
import { readBuiltinApplications } from "./fixtures";
import { listBuiltinPanels } from "@ontomato/builtin-panels";
import { beforeEach, it, vi } from "vitest";
import { components } from "../../../../../apps-sdk/src/catalogue";

const { query } = vi.hoisted(() => ({ query: vi.fn() }));
vi.mock("../../../infrastructure/postgres-transaction", () => ({
  transaction: (action: (client: { query: typeof query }) => unknown) => action({ query }),
}));
vi.mock("../../app-builder/sdk", () => ({
  readCurrentAppSdkComponents: async () => ({
    version: "test",
    digest: "0".repeat(64),
    catalogue: {
      version: "test",
      components: components.map((component) => ({
        ...component,
        ports: { props: [], slots: [], events: [] },
      })),
    },
  }),
}));


const { registerBuiltinProducts } = await import("../../product-panels/builtin-products");
const { validateApplicationPanelReferences } = await import("../../product-panels/current");

async function stageShippedPanels() {
  const bundle = await mkdtemp(path.join(os.tmpdir(), "builtin-startup-validation-"));
  const index: string[] = [];
  for (const panel of listBuiltinPanels()) {
    const owner = path.join(bundle, panel.domain);
    await mkdir(owner, { recursive: true });
    await symlink(panel.dir, path.join(owner, panel.name));
    index.push(panel.relative);
  }
  await writeFile(path.join(bundle, "index.json"), JSON.stringify(index.sort()));
  return bundle;
}

beforeEach(() => {
  vi.resetAllMocks();
  query.mockResolvedValue({ rows: [] });
});

it("validates the shipped built-in application frame and conversation references", async () => {
  const bundle = await stageShippedPanels();
  try {
    await registerBuiltinProducts(bundle);

    for (const { declaration, framePanelId } of readBuiltinApplications()) {
      const entries = declaration.panelUses ?? [];
      const frameConversationEntryIds = entries.filter(isFrameConversationEntry).map(entry => entry.id);
      if (framePanelId === undefined && !frameConversationEntryIds.length) continue;
      await validateApplicationPanelReferences({
        domainId: null,
        framePanelId,
        frameConversationEntryIds,
        uses: entries.filter(isApplicationPanelUse).map(({ id, panelId, pageComposer }) => ({ id, panelId, pageComposer })),
        delivery: { panels: [], projections: [] },
      });
    }
  } finally {
    await rm(bundle, { recursive: true, force: true });
  }
});
