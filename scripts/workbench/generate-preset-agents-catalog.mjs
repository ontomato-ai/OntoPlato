import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
export const REPO_ROOT = resolve(HERE, "../..");
export const PRESET_AGENTS_CATALOG_RELATIVE_PATH =
  "packages/data-engine-core/src/main/resources/productstorage/preset-agents.generated.json";
export const PRESET_AGENTS_CATALOG_PATH = join(REPO_ROOT, PRESET_AGENTS_CATALOG_RELATIVE_PATH);

export async function generatePresetAgentsCatalog(repoRoot = REPO_ROOT) {
  const [
    { presetAgentsForDomainSeed },
    { assistantAgentDefinitionSchema },
    { extractAgentReferenceEdges },
  ] = await Promise.all([
    import(pathToFileURL(join(repoRoot, "packages/workbench-server/src/services/assistant/preset-definitions.ts")).href),
    import(pathToFileURL(join(repoRoot, "packages/contracts/src/assistant-chat.ts")).href),
    import(pathToFileURL(join(repoRoot, "packages/contracts/src/product-reference-edges.ts")).href),
  ]);

  const presetAgents = await presetAgentsForDomainSeed(join(repoRoot, "skills", "en"));
  const presets = presetAgents.map((preset, index) => {
    const icon = "icon" in preset && preset.icon !== undefined ? preset.icon : null;
    const fixedId = "id" in preset && preset.id !== undefined ? preset.id : null;
    const builtInSkills = "builtInSkills" in preset && preset.builtInSkills !== undefined ? [...preset.builtInSkills] : [];
    const supportedCallbacks = "supportedCallbacks" in preset && preset.supportedCallbacks !== undefined
      ? [...preset.supportedCallbacks]
      : [];
    // Validate against the shared assistant definition contract at build time so Java never parses bodies.
    assistantAgentDefinitionSchema.parse({
      id: fixedId ?? "00000000-0000-4000-8000-000000000000",
      name: preset.name,
      description: preset.description,
      icon,
      enabled: true,
      applicationId: preset.applicationId,
      engine: null,
      modelSelection: { modelId: null },
      skills: [...preset.skills],
      classNames: [],
      enabledMcpServiceIds: [],
      delegationTargets: [...preset.delegationTargets],
      starterPrompts: [],
      sortOrder: index,
      systemPrompt: "preset-validated",
      executionUserId: null,
    });

    const definition = {
      kind: preset.kind,
      name: preset.name,
      description: preset.description,
      icon,
      enabled: true,
      systemPrompt: null,
      engine: null,
      modelSelection: { modelId: null },
      skills: [...preset.skills],
      classNames: [],
      enabledMcpServiceIds: [],
      delegationTargets: [...preset.delegationTargets],
      starterPrompts: [],
      sortOrder: index,
      applicationId: preset.applicationId,
      executionUserId: null,
    };

    return {
      ...(fixedId !== null ? { id: fixedId } : {}),
      kind: preset.kind,
      name: preset.name,
      sortOrder: index,
      applicationId: preset.applicationId,
      ...(builtInSkills.length > 0 ? { builtInSkills } : {}),
      ...(supportedCallbacks.length > 0 ? { supportedCallbacks } : {}),
      definition,
      references: extractAgentReferenceEdges(definition),
    };
  });

  return {
    schemaVersion: 1,
    presets,
  };
}

export function serializePresetAgentsCatalog(catalog) {
  return `${JSON.stringify(catalog, null, 2)}\n`;
}

async function main(args) {
  const check = args.includes("--check");
  const stdout = args.includes("--stdout");
  const catalog = await generatePresetAgentsCatalog(REPO_ROOT);
  const serialized = serializePresetAgentsCatalog(catalog);

  if (stdout) {
    process.stdout.write(serialized);
    return;
  }

  if (check) {
    if (!existsSync(PRESET_AGENTS_CATALOG_PATH)) {
      throw new Error(
        `Missing generated catalog at ${PRESET_AGENTS_CATALOG_RELATIVE_PATH}. Run 'pnpm build:preset-agents' to generate it.`,
      );
    }
    const existing = readFileSync(PRESET_AGENTS_CATALOG_PATH, "utf8");
    if (existing !== serialized) {
      throw new Error(
        `Generated catalog drift detected in ${PRESET_AGENTS_CATALOG_RELATIVE_PATH}. Run 'pnpm build:preset-agents' to update it.`,
      );
    }
    return;
  }

  mkdirSync(dirname(PRESET_AGENTS_CATALOG_PATH), { recursive: true });
  writeFileSync(PRESET_AGENTS_CATALOG_PATH, serialized, "utf8");
  console.log(`Generated ${PRESET_AGENTS_CATALOG_RELATIVE_PATH}: ${catalog.presets.length} preset agents`);
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main(process.argv.slice(2)).catch((error) => {
    console.error(`[preset-agents-catalog] ${error instanceof Error ? error.message : String(error)}`);
    process.exitCode = 1;
  });
}
