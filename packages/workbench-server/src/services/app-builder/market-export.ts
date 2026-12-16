import AdmZip from "adm-zip";
import semver from "semver";
import type { z } from "zod";
import type { MarketExportPreview, marketApplicationExportRequestSchema } from "@ontomato/contracts/market";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import { verifyCredentialIdentity } from "../../identity/credential-identity";
import { resolveLocale } from "../../i18n";
import { parseComponentPackageRef } from "@ontomato/contracts/component-reference";
import { METRIC_CHART_COMPONENT } from "@ontomato/contracts/product-panels";
import { createOntologyModelReadAdapter } from "../ontology-model/model-reads";
import { readBuildInfo } from "../../content/build-info";
import { PlatformOntologyOwnerReaders, type OwnerReadResult } from "../platform-ontology/owners";
import { readSkillView } from "../skills/view";
import { readPolicyWorkbenchObjects } from "../governance/policy-catalog";
import { HttpError } from "../../utils/errors";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import type { AssistantOwner } from "../assistant/store";
import { MARKET_MANIFEST_NAME, MarketPackageError, marketPayloadChecksum, marketPlatformCore, marketSlug, parseMarketManifest, type MarketManifest } from "../market/manifest";
import { createApplicationPackage, inspectApplicationPayload } from "./application-package";
import { applicationProvidedMembers, canDisableApplicationUsePoint, prepareApplicationExportInputs, validateApplicationInputs, validateApplicationProvides } from "./market-inputs";
import { readApplicationExportDependencies } from "./market-owner";
import { readApplicationExport } from "./package-service";
import { decodeFileText } from "./source-codec";

type SiteInput = Extract<MarketManifest["inputs"][number], { type: "site" }>;

async function prepareExport(owner: AssistantOwner, credentials: AssistantCredentials, appId: string) {
  const { name, files, sdk, published } = await readApplicationExport(owner, credentials, appId);
  const portable = files.filter(file => !/^projections\/[^/]+\.json$/u.test(file.path) ||
    JSON.parse(decodeFileText(file)).componentId !== METRIC_CHART_COMPONENT);
  let zip = new AdmZip(createApplicationPackage(name, portable, sdk, credentials.locale));
  let payload = new Map(zip.getEntries().map(entry => [entry.entryName, entry.getData()]));
  let inspected = inspectApplicationPayload(payload, sdk, credentials.locale);
  const exportRefKinds = new Set(["PANEL", "PROJECTION", "COMPONENT", "COMPONENT_PACKAGE", "SKILL"]);
  const seenRefs = new Set<string>();
  const marketRefs: Array<{ kind: string; id: string }> = [];
  for (const dep of inspected.dependencies) {
    if (dep.source === "sdk" || dep.id.startsWith("builtin-product-") || dep.id.startsWith("preset:")) continue;
    if (!exportRefKinds.has(dep.kind)) continue;
    let refId = dep.id;
    if (dep.kind === "SKILL" && dep.id.startsWith("{")) {
      try {
        const parsed = JSON.parse(dep.id) as { name?: unknown; id?: unknown; namespace?: { kind?: unknown } };
        if (parsed.namespace?.kind === "provider") continue;
        if (typeof parsed.name === "string" && parsed.name.length > 0) refId = parsed.name;
        else if (typeof parsed.id === "string" && parsed.id.length > 0) refId = parsed.id;
      } catch {
        // Keep raw identifier if not JSON-encoded.
      }
    }
    const key = `${dep.kind}:${refId}`;
    if (seenRefs.has(key)) continue;
    seenRefs.add(key);
    marketRefs.push({ kind: dep.kind, id: refId });
  }
  const installations = marketRefs.length
    ? await readApplicationExportDependencies(appId, marketRefs, !published, credentials)
    : [];
  const prepared = prepareApplicationExportInputs(inspected, installations);
  if (prepared.rewritten) {
    zip = new AdmZip(createApplicationPackage(name, prepared.files, sdk, credentials.locale));
    payload = new Map(zip.getEntries().map(entry => [entry.entryName, entry.getData()]));
    inspected = inspectApplicationPayload(payload, sdk, credentials.locale);
  }
  const slots = prepared.inputs;
  const siteSlots = slots.filter((slot): slot is SiteInput => slot.type === "site");
  if (siteSlots.some(slot => slot.inputType === "FIELD")) {
    const fields = await createOntologyModelReadAdapter(owner, credentials).list("platform:Attribute");
    for (const slot of siteSlots.filter(input => input.inputType === "FIELD")) {
      const field = fields.find(row => row.fields.className === slot.constraints.objectType && row.fields.name === slot.constraints.sourceId);
      if (!field) throw new HttpError(409, `Cannot export application field ${slot.constraints.sourceId}`, "MARKET_APPLICATION_INPUT_UNAVAILABLE");
      slot.constraints.fieldType = field.fields.type;
      slot.title = field.label;
    }
  }
  if (siteSlots.some(slot => ["PANEL", "PROJECTION", "COMPONENT", "AGENT"].includes(slot.inputType))) {
    const { catalog } = await readPolicyWorkbenchObjects(owner.domainId, credentials.locale);
    const byType = { PANEL: catalog.panels, PROJECTION: catalog.projections, COMPONENT: catalog.components, AGENT: catalog.agents };
    for (const slot of siteSlots) {
      const items = byType[slot.inputType as keyof typeof byType];
      const match = items?.find(item => item.id === slot.constraints.sourceId);
      if (match) slot.title = match.label;
    }
  }
  const kinds = new Set(siteSlots.map(slot => slot.inputType));
  const native = new PlatformOntologyOwnerReaders(owner, credentials);
  function assignLabels(kind: string, items: readonly { id: string; name: string }[]) {
    const byId = new Map(items.map(item => [item.id, item.name]));
    for (const slot of siteSlots.filter(input => input.inputType === kind)) {
      const label = byId.get(String(slot.constraints.sourceId));
      if (label) slot.title = label;
    }
  }
  function answer<T>(result: OwnerReadResult<T>): T {
    if (!result.ok) throw new HttpError(result.status === "refused" ? 403 : 502, result.reason, "MARKET_INPUT_OWNER_UNAVAILABLE");
    return result.data;
  }
  if (kinds.has("ACTION")) assignLabels("ACTION", answer(await native.actions()));
  if (kinds.has("METRIC")) assignLabels("METRIC", answer(await native.metricViews()));
  if (kinds.has("OBJECT_TYPE")) assignLabels("OBJECT_TYPE",
    (await createOntologyModelReadAdapter(owner, credentials).objectTypeOptions()).options
      .map(item => ({ id: String(item.value), name: item.label })));
  if (kinds.has("COMPONENT_PACKAGE")) assignLabels("COMPONENT_PACKAGE",
    siteSlots.filter(slot => slot.inputType === "COMPONENT_PACKAGE").map(slot => {
      const id = String(slot.constraints.sourceId);
      return { id, name: parseComponentPackageRef(id).name };
    }));
  if (kinds.has("SKILL")) assignLabels("SKILL", (await readSkillView(owner.domainId, credentials)).registry.getSkills()
    .map(entry => ({ id: entry.skill.name, name: entry.skill.name })));
  return { zip, payload, inspected, slots, name };
}

export async function previewMarketApplicationExport(owner: AssistantOwner, credentials: AssistantCredentials, appId: string): Promise<MarketExportPreview> {
  const { inspected, slots, name } = await prepareExport(owner, credentials, appId);
  const { declaration, entry } = inspected.source.application;
  const identity = await verifyCredentialIdentity((credentials.token ?? credentials.apiKey)!, credentials.token ? "token" : "apiKey");
  const publisher = marketSlug(identity.domainName ?? "") || marketSlug(owner.domainId);
  const englishName = Object.entries(declaration.names).find(([locale]) => locale === "en" || locale.startsWith("en-"))?.[1];
  const appSlug = marketSlug(englishName ?? "") || marketSlug(entry.path.split("/").filter(Boolean).at(-1) ?? "") || marketSlug(appId);
  const buildVersion = readBuildInfo().version;
  return {
    defaults: {
      id: `${publisher}:application:${appSlug}`,
      version: "1.0.0",
      title: name,
      description: localizedApplicationText(declaration.descriptions, resolveLocale(credentials.locale))?.trim() || name,
      sourceLevel: "private",
      maintainerName: identity.userName?.trim() || identity.loginCode || "",
      platformRange: semver.parse(buildVersion) ? `~${marketPlatformCore(buildVersion)}` : "",
    },
    slots: slots.map(slot => slot.type === "package"
      ? {
          key: slot.key, title: slot.title, inputType: "PACKAGE",
          constraints: { id: slot.id, versionRange: slot.versionRange, uses: slot.uses },
          usePoints: slot.usePoints, disableableUsePoints: slot.usePoints.filter(canDisableApplicationUsePoint),
        }
      : {
          key: slot.key, title: slot.title, inputType: slot.inputType, constraints: slot.constraints,
          usePoints: slot.usePoints, disableableUsePoints: slot.usePoints.filter(canDisableApplicationUsePoint),
        }),
  };
}

export async function exportMarketApplication(owner: AssistantOwner, credentials: AssistantCredentials, appId: string,
  request: z.infer<typeof marketApplicationExportRequestSchema>) {
  const { zip, payload, inspected, slots } = await prepareExport(owner, credentials, appId);
  const { inputs: supplements = {}, ...release } = request;
  const known = new Set(slots.map(slot => slot.key));
  for (const key of Object.keys(supplements)) {
    if (!known.has(key)) throw new HttpError(400, `Unknown application input: ${key}`, "MARKET_APPLICATION_INPUT_INVALID");
  }
  try {
    const manifest = parseMarketManifest({
      ...release,
      kind: "application",
      provides: applicationProvidedMembers(inspected.source),
      inputs: slots.map(slot => {
        const supplement = supplements[slot.key];
        return { ...slot, ...supplement,
          ...(supplement?.required === false && supplement.disableWhenMissing === undefined
            && { disableWhenMissing: slot.usePoints.filter(canDisableApplicationUsePoint) }) };
      }),
      checksum: marketPayloadChecksum(payload),
    });
    validateApplicationProvides(inspected, manifest.provides);
    validateApplicationInputs(inspected, manifest.inputs);
    zip.addFile(MARKET_MANIFEST_NAME, Buffer.from(JSON.stringify(manifest, null, 2)));
    return zip.toBuffer();
  } catch (error) {
    if (error instanceof MarketPackageError) throw new HttpError(400, error.message, "MARKET_PACKAGE_INVALID");
    throw error;
  }
}
