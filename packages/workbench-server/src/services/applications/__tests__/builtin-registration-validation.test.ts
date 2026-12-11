import { mkdtemp, mkdir, rm, symlink, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { listBuiltinPanels } from "@ontomato/builtin-panels";
import { beforeEach, expect, it, vi } from "vitest";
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
const { validateBuiltinApplicationReferences } = await import("../register");
const { workbenchApplications } = await import("../builtins");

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

it("validates the shipped built-in application registration chain without an ops frame", async () => {
  const bundle = await stageShippedPanels();
  try {
    await registerBuiltinProducts(bundle);

    await expect(validateBuiltinApplicationReferences(workbenchApplications)).resolves.toBeUndefined();
  } finally {
    await rm(bundle, { recursive: true, force: true });
  }
});
