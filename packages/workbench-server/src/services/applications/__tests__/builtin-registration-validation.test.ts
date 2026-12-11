import { mkdtemp, mkdir, readFile, rm, symlink, writeFile } from "node:fs/promises";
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

it("keeps Workbench built-in detail entries out of domain defaults and 4.1.9 permission mappings while retaining Turn evidence", async () => {
  const detailEntries = new Set<string>();
  for (const app of workbenchApplications) {
    for (const use of app.declaration.panelUses ?? []) {
      if ("detailOf" in use && typeof use.detailOf === "string" && use.detailOf.trim()) {
        detailEntries.add(`${app.id}/${use.id}`);
      }
    }
  }
  expect(detailEntries).toEqual(new Set([
    "home/home-object-detail-body",
    "agents/agents-agent-detail",
    "operations/ops-autotest-case-artifact",
  ]));
  expect(detailEntries.has("operations/ops-turn-evidence")).toBe(false);

  const authDir = path.resolve(import.meta.dirname, "../../../../../data-engine-core/src/main/resources/authorization");
  const defaults = JSON.parse(await readFile(path.join(authDir, "domain-default-object-grants.json"), "utf8")) as {
    entries: Record<string, { keys: string[] }>;
  };
  const allDefaultEntries = new Set(Object.values(defaults.entries).flatMap(group => group.keys));
  for (const detailKey of detailEntries) {
    expect(allDefaultEntries.has(detailKey)).toBe(false);
  }
  expect(allDefaultEntries.has("operations/ops-turn-evidence")).toBe(true);

  const mappings = JSON.parse(await readFile(path.join(authDir, "v419-permission-mappings.json"), "utf8")) as Array<{
    target?: { kind?: string; key?: string };
  }>;
  const mappedEntries = new Set(mappings.filter(r => r.target?.kind === "ENTRY").map(r => r.target?.key));
  for (const detailKey of detailEntries) {
    expect(mappedEntries.has(detailKey)).toBe(false);
  }
  expect(mappedEntries.has("operations/ops-turn-evidence")).toBe(true);
});
