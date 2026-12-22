import { createHash } from "node:crypto";
import semver from "semver";
import type { MarketInputTarget, MarketInstallation } from "@ontomato/contracts/market";
import { parseComponentPackageRef, parseComponentReference } from "@ontomato/contracts/component-reference";
import { type WorkspaceFile } from "@ontomato/contracts/workspaces";
import { supportedLocales, tForLocale } from "../../i18n";
import { HttpError } from "../../utils/errors";
import { marketKindOf, type MarketManifest, type MarketPackageInput } from "../market/manifest";
import { mapApplicationLiterals, packageDependencies, type InspectedApplicationPackage, type PackageDependency, type PackageSource } from "./application-package";
import { canonicalJsonString, decodeFileText, parseApplicationSource } from "./source-codec";

type Segment = string | number;
type Row = Record<string, unknown>;
type SiteInput = Extract<MarketManifest["inputs"][number], { type: "site" }>;
export type ApplicationMemberKind = "PANEL" | "PROJECTION";
interface SiteReference {
  type: PackageDependency["kind"] | "FIELD";
  source: string;
  file: string;
  path: Segment[];
  objectType?: string;
}

/** Application members exposed to dependent packages are the source IDs of its owned panels and projections. */
export function applicationProvidedMembers(source: Pick<PackageSource, "panels" | "projections">): string[] {
  return [...source.panels.map(panel => panel.id), ...source.projections.map(projection => projection.id)];
}

function installedApplicationMemberProducts(products: MarketInstallation["products"]) {
  return products.flatMap(product =>
    product.ownership === "installed" && (product.kind === "PANEL" || product.kind === "PROJECTION") && product.sourceId
      ? [{ kind: product.kind as ApplicationMemberKind, id: product.id, sourceId: product.sourceId }]
      : [],
  );
}

/** Installed application members use the same sourceId values persisted on owned panel and projection products. */
export function installedApplicationMembers(products: MarketInstallation["products"]): string[] {
  return installedApplicationMemberProducts(products).map(product => product.sourceId);
}

export function isComponentPackageProductKind(kind: string): boolean {
  return kind === "PLATFORM_COMPONENT_PACKAGE"
    || kind === "DOMAIN_COMPONENT_PACKAGE"
    || kind === "COMPONENT_PACKAGE";
}

export function findComponentPackageRootProduct(products: MarketInstallation["products"]) {
  return products.find(product => product.ownership === "installed" && isComponentPackageProductKind(product.kind));
}

function canonicalComponentDeclarationId(product: { id: string; sourceId?: string }): string {
  if (product.sourceId) return product.sourceId;
  const ref = parseComponentReference(product.id);
  return ref.source === "domain-package" || ref.source === "platform-package" ? ref.declarationId : product.id;
}

export function resolveInstalledComponentPackageRoot(
  installation: Pick<MarketInstallation, "id" | "products">,
): string {
  const root = findComponentPackageRootProduct(installation.products);
  if (!root) {
    throw new HttpError(
      409,
      `Installed component package dependency ${installation.id} has no package root product`,
      "MARKET_DEPENDENCY_MEMBER_MISSING",
      { id: installation.id, kind: "COMPONENT_PACKAGE" },
    );
  }
  return root.id;
}

export function resolveInstalledComponentMember(
  installation: Pick<MarketInstallation, "id" | "products">,
  current: string,
): string {
  const ref = parseComponentReference(current);
  if (ref.source !== "domain-package" && ref.source !== "platform-package") {
    throw invalidInput(`A component package can only supply packaged component references: ${current}`);
  }
  const components = installation.products.filter(
    product => product.ownership === "installed" && product.kind === "COMPONENT",
  );
  const match = components.find(product => {
    if (product.sourceId && product.sourceId === ref.declarationId) return true;
    const installed = parseComponentReference(product.id);
    return (installed.source === "domain-package" || installed.source === "platform-package")
      && (installed.declarationId === ref.declarationId || installed.memberName === ref.memberName);
  });
  if (match) return match.id;
  if (components.length === 0) {
    const root = findComponentPackageRootProduct(installation.products);
    if (root) return `${root.id}:${ref.memberName}`;
  }
  throw new HttpError(
    409,
    `Installed component package dependency ${installation.id} does not provide component ${ref.declarationId}`,
    "MARKET_DEPENDENCY_MEMBER_MISSING",
    { id: installation.id, kind: "COMPONENT", member: ref.declarationId },
  );
}

export function resolveInstalledSkillMember(
  installation: Pick<MarketInstallation, "id" | "products">,
  current: string,
): string {
  const skills = installation.products.filter(
    product => product.ownership === "installed" && product.kind === "SKILL",
  );
  const match = skills.find(product => product.sourceId === current || product.id === current) ?? skills[0];
  if (!match) {
    throw new HttpError(
      409,
      `Installed skill dependency ${installation.id} does not provide skill ${current}`,
      "MARKET_DEPENDENCY_MEMBER_MISSING",
      { id: installation.id, kind: "SKILL", member: current },
    );
  }
  return match.id;
}

export function resolveInstalledApplicationMember(
  installation: Pick<MarketInstallation, "id" | "products">,
  kind: ApplicationMemberKind,
  memberId: string,
): string {
  const product = installedApplicationMemberProducts(installation.products).find(
    item => item.kind === kind && item.sourceId === memberId,
  );
  if (!product) {
    throw new HttpError(
      409,
      `Installed application dependency ${installation.id} does not provide ${kind.toLowerCase()} member ${memberId}`,
      "MARKET_DEPENDENCY_MEMBER_MISSING",
      { id: installation.id, kind, member: memberId },
    );
  }
  return product.id;
}

const object = (value: unknown): Row | undefined =>
  value && typeof value === "object" && !Array.isArray(value) ? value as Row : undefined;
const pointerToken = (value: Segment) => String(value).replaceAll("~", "~0").replaceAll("/", "~1");
const point = (file: string, path: readonly Segment[]) =>
  `${file}#${path.length ? "/" + path.map(pointerToken).join("/") : ""}`;
const inputKey = (type: string, id: string, objectType?: string) =>
  `${type.toLowerCase()}-${createHash("sha256").update(JSON.stringify([type, objectType, id])).digest("hex").slice(0, 16)}`;

function builtIn(dependency: PackageDependency): boolean {
  return dependency.source === "sdk" || dependency.id.startsWith("builtin-product-") ||
    dependency.id.startsWith("preset:") || (dependency.kind === "OBJECT_TYPE" && dependency.id.startsWith("platform:"));
}

function documents(files: readonly WorkspaceFile[]): Map<string, Row> {
  return new Map(files.filter(file => file.path === "application.json" || /^projections\/[^/]+\.json$/u.test(file.path) ||
    /^panels\/[^/]+\/panel\.json$/u.test(file.path))
    .map(file => [file.path, JSON.parse(decodeFileText(file)) as Row]));
}

function referenceKey(type: SiteReference["type"], path: readonly Segment[], parents: readonly Row[]) {
  const key = path.at(-1);
  const parent = parents.at(-1);
  switch (type) {
    case "COMPONENT": return key === "componentId" || path.includes("components");
    case "COMPONENT_PACKAGE": return path[0] === "delivery" && path[1] === "packages";
    case "PANEL": return key === "panelId" || key === "framePanelId" || path.includes("panelIds") || path[1] === "panels";
    case "PROJECTION": return key === "projectionId" || path.includes("projectionIds") || path[1] === "projections";
    case "OBJECT_TYPE": return key === "className" || key === "objectType" || path.includes("objectTypes") ||
      (key === "id" && path.at(-2) === "type");
    case "ACTION": return (parent?.kind === "Action" && key === "id") ||
      (parent?.className === "platform:Action" && key === "primaryKey");
    case "AGENT": return path.includes("defaultAgent") || path[1] === "agents" ||
      (parent?.kind === "id" && key === "id") || key === "primaryKey";
    case "SKILL": return path[0] === "delivery" && path[1] === "skills";
    case "METRIC": return key === "metricId" || (parent?.className === "platform:MetricView" && key === "primaryKey");
    default: return key === "primaryKey";
  }
}

function datumObjectType(
  datum: Row | undefined,
  inputs: Row | undefined,
): { objectType: string; fromInstancesClassName: boolean } | undefined {
  const source = object(datum?.source);
  const sourceType = object(source?.type);
  const typeId = sourceType && sourceType.kind !== "Relationship" && sourceType.kind !== "PlatformObjectType"
    ? sourceType.id
    : undefined;
  const instancesClassName = sourceType?.id === "platform:ObjectType" && datum?.read === "instances"
    ? object(object(datum?.params)?.className)?.literal
    : undefined;
  const literalClassName = object(object(source?.object)?.literal)?.className;
  const inputName = object(source?.object)?.input;
  const inputPort = typeof inputName === "string" ? object(inputs?.[inputName]) : undefined;
  const inputObjectType = inputPort?.kind === "object" && typeof inputPort.objectType === "string" && inputPort.objectType !== "@any"
    ? inputPort.objectType
    : undefined;
  const type = typeId ?? instancesClassName ?? literalClassName ?? inputObjectType;
  if (typeof type !== "string" || type.startsWith("platform:")) return undefined;
  return { objectType: type, fromInstancesClassName: typeId === undefined && type === instancesClassName };
}

function fieldReferenceObjectType(
  path: readonly Segment[],
  datumSourceTypes: ReadonlyMap<string, string>,
  singleSourceType: string | undefined,
): string | undefined {
  const leaf = path.at(-1);
  if (path[0] === "data") {
    if (typeof path[1] !== "string" || path[2] !== "params") return undefined;
    const datumType = datumSourceTypes.get(path[1]);
    if (!datumType) return undefined;
    // Literal field lists in `data.<datum>.params.fields`, excluding `{ input }` port names.
    if (path[3] === "fields" && path[4] === "literal") {
      return path.length === 5 || (path.length === 6 && typeof leaf === "number") ? datumType : undefined;
    }
    // Filter and sort field keys: `params.filters.literal[i].field`, `params.sort.literal.field`, `params.sort.literal[i].field`.
    if ((path[3] === "filters" || path[3] === "sort") && path[4] === "literal" && leaf === "field") {
      return datumType;
    }
    return undefined;
  }
  if (!singleSourceType) return undefined;
  // Operation bindings reference row ontology fields only via `target.rowField` or `params.<name>.rowField`.
  if (path[0] === "operations") {
    const isTargetRowField = path.length === 4 && typeof path[1] === "string" && path[2] === "target" && path[3] === "rowField";
    const isParamRowField = path.length === 5 && typeof path[1] === "string" && path[2] === "params" && typeof path[3] === "string" && path[4] === "rowField";
    return isTargetRowField || isParamRowField ? singleSourceType : undefined;
  }
  // Display/config field references (e.g. `config.field`, `config.items[i].field`, `rowActions.items[i].when.field`),
  // excluding `columns[].resultFrom.field` which picks a key from an operation result JSON.
  if (path[0] === "config") {
    if (leaf === "rowField") return singleSourceType;
    if (leaf === "field" && path.at(-2) !== "resultFrom") return singleSourceType;
  }
  return undefined;
}

function references(pack: Pick<InspectedApplicationPackage, "files" | "source">): SiteReference[] {
  const deps = packageDependencies(pack.source).filter(dep => !builtIn(dep));
  const byId = new Map<string, PackageDependency[]>();
  for (const dep of deps) byId.set(dep.id, [...(byId.get(dep.id) ?? []), dep]);
  const refs: SiteReference[] = [];
  for (const [file, root] of documents(pack.files)) {
    const data = object(root.data);
    const inputs = object(root.inputs);
    const datumSourceTypes = new Map<string, string>();
    const instancesClassDatums = new Set<string>();
    const sourceTypes = new Set<string>();
    for (const [datumKey, value] of Object.entries(data ?? {})) {
      const resolved = datumObjectType(object(value), inputs);
      if (resolved) {
        datumSourceTypes.set(datumKey, resolved.objectType);
        if (resolved.fromInstancesClassName) instancesClassDatums.add(datumKey);
        sourceTypes.add(resolved.objectType);
      }
    }
    const singleSourceType = sourceTypes.size === 1 ? [...sourceTypes][0] : undefined;
    function visit(value: unknown, path: Segment[], parents: Row[]) {
      if (typeof value === "string") {
        for (const dep of byId.get(value) ?? []) {
          if (referenceKey(dep.kind, path, parents)) refs.push({ type: dep.kind, source: value, file, path });
        }
        if (
          path.length === 5
          && path[0] === "data"
          && typeof path[1] === "string"
          && path[2] === "params"
          && path[3] === "className"
          && path[4] === "literal"
          && instancesClassDatums.has(path[1])
          && datumSourceTypes.get(path[1]) === value
        ) {
          refs.push({ type: "OBJECT_TYPE", source: value, file, path });
        }
        const fieldObjectType = fieldReferenceObjectType(path, datumSourceTypes, singleSourceType);
        if (fieldObjectType) {
          refs.push({ type: "FIELD", source: value, file, path, objectType: fieldObjectType });
        }
        return;
      }
      if (Array.isArray(value)) {
        value.forEach((child, index) => visit(child, [...path, index], parents));
      } else if (object(value)) {
        const row = value as Row;
        if (path[0] === "delivery" && path[1] === "skills") {
          const name = row.id ?? row.name;
          const dependency = typeof name === "string"
            ? deps.find(dep => {
              if (dep.kind !== "SKILL") return false;
              if (dep.id === name || dep.id === JSON.stringify(row)) return true;
              try {
                const parsed = JSON.parse(dep.id) as Record<string, unknown>;
                return (parsed.id ?? parsed.name) === name;
              } catch {
                return false;
              }
            })
            : undefined;
          if (dependency && typeof name === "string") {
            refs.push({ type: "SKILL", source: name, file, path: [...path, row.id !== undefined ? "id" : "name"] });
          }
        }
        for (const [key, child] of Object.entries(row)) visit(child, [...path, key], [...parents, row]);
      }
    }
    visit(root, [], []);
  }
  for (const file of pack.files.filter(file => file.path.endsWith("/panel.mjs"))) {
    const literals = new Set<string>();
    mapApplicationLiterals(decodeFileText(file), literal => {
      if (byId.has(literal)) literals.add(literal);
      return literal;
    });
    for (const literal of literals) {
      const matches = byId.get(literal)!;
      if (matches.length !== 1) throw invalidInput(`Ambiguous application script reference: ${file.path}`);
      refs.push({ type: matches[0].kind, source: literal, file: file.path, path: ["literal", literal] });
    }
  }
  return refs;
}

export function applicationInputSlots(pack: Pick<InspectedApplicationPackage, "files" | "source">): SiteInput[] {
  const slots = new Map<string, SiteInput>();
  for (const ref of references(pack)) {
    const key = inputKey(ref.type, ref.source, ref.objectType);
    let input = slots.get(key);
    if (!input) {
      input = {
        key, title: ref.source, type: "site", inputType: ref.type, required: true, usePoints: [],
        constraints: { sourceId: ref.source, ...(ref.objectType && { objectType: ref.objectType }) },
        ...(ref.objectType && { dependsOn: [inputKey("OBJECT_TYPE", ref.objectType)] }),
      };
      slots.set(key, input);
    }
    input.usePoints.push(point(ref.file, ref.path));
  }
  return [...slots.values()].sort((a, b) => Number(a.inputType === "FIELD") - Number(b.inputType === "FIELD"));
}

export function prepareApplicationExportInputs(
  pack: Pick<InspectedApplicationPackage, "files" | "source">,
  installations: readonly MarketInstallation[],
): { files: WorkspaceFile[]; rewritten: boolean; inputs: MarketManifest["inputs"] } {
  interface InstalledExportTarget {
    installation: MarketInstallation;
    kind: string;
    canonicalValue: string;
    memberUse?: string;
    scopes: readonly ("deployment" | "domain")[];
    checkOwnedCollision: boolean;
  }
  const installedTargets = new Map<string, InstalledExportTarget>();
  for (const installation of installations) {
    const marketKind = marketKindOf(installation.id);
    if (marketKind === "application" && installation.scope.kind === "domain") {
      for (const product of installedApplicationMemberProducts(installation.products)) {
        installedTargets.set(`${product.kind}:${product.id}`, {
          installation,
          kind: product.kind,
          canonicalValue: product.sourceId,
          memberUse: product.sourceId,
          scopes: ["domain"],
          checkOwnedCollision: true,
        });
      }
    } else if (marketKind === "component-package") {
      const root = findComponentPackageRootProduct(installation.products);
      if (root) {
        installedTargets.set(`COMPONENT_PACKAGE:${root.id}`, {
          installation,
          kind: "COMPONENT_PACKAGE",
          canonicalValue: root.sourceId ?? parseComponentPackageRef(root.id).name,
          scopes: ["deployment", "domain"],
          checkOwnedCollision: false,
        });
      }
      for (const product of installation.products) {
        if (product.ownership !== "installed" || product.kind !== "COMPONENT") continue;
        const declarationId = canonicalComponentDeclarationId(product);
        installedTargets.set(`COMPONENT:${product.id}`, {
          installation,
          kind: "COMPONENT",
          canonicalValue: declarationId,
          memberUse: declarationId,
          scopes: ["deployment", "domain"],
          checkOwnedCollision: false,
        });
      }
    } else if (marketKind === "skill" && installation.scope.kind === "domain") {
      for (const product of installation.products) {
        if (product.ownership !== "installed" || product.kind !== "SKILL") continue;
        const skillName = product.sourceId ?? product.id;
        installedTargets.set(`SKILL:${product.id}`, {
          installation,
          kind: "SKILL",
          canonicalValue: skillName,
          memberUse: skillName,
          scopes: ["domain"],
          checkOwnedCollision: false,
        });
      }
    }
  }
  const refs = references(pack);
  const matched = refs.flatMap(ref => {
    const target = installedTargets.get(`${ref.type}:${ref.source}`);
    return target ? [{ ref, ...target }] : [];
  });
  if (!matched.length) {
    return { files: pack.files, rewritten: false, inputs: applicationInputSlots(pack) };
  }

  const owned = new Set(applicationProvidedMembers(pack.source));
  const rows = documents(pack.files);
  const scriptRewrites = new Map<string, Map<string, string>>();
  const grouped = new Map<string, {
    installation: MarketInstallation;
    scopes: readonly ("deployment" | "domain")[];
    members: Set<string>;
    usePoints: string[];
  }>();
  const claimedUsePoints = new Set<string>();
  let didRewrite = false;

  for (const { ref, installation, kind, canonicalValue, memberUse, scopes, checkOwnedCollision } of matched) {
    if (checkOwnedCollision && owned.has(canonicalValue)) {
      throw new HttpError(
        409,
        `Cannot export application because owned ${kind.toLowerCase()} '${canonicalValue}' collides with dependency member '${canonicalValue}' from ${installation.id}`,
        "MARKET_APPLICATION_MEMBER_CONFLICT",
        { id: installation.id, kind, member: canonicalValue },
      );
    }
    let usePoint: string;
    if (ref.file.endsWith("/panel.mjs")) {
      if (ref.source !== canonicalValue) {
        const rewrites = scriptRewrites.get(ref.file) ?? new Map<string, string>();
        const collides = [...rewrites].some(([before, after]) => before !== ref.source && after === canonicalValue)
          || refs.some(other => other.file === ref.file && other.source === canonicalValue && !installedTargets.has(`${other.type}:${other.source}`));
        if (collides) {
          throw new HttpError(
            409,
            `Cannot export application because script '${ref.file}' has a conflicting reference for member '${canonicalValue}' from ${installation.id}`,
            "MARKET_APPLICATION_MEMBER_CONFLICT",
            { id: installation.id, kind, member: canonicalValue },
          );
        }
        rewrites.set(ref.source, canonicalValue);
        scriptRewrites.set(ref.file, rewrites);
        didRewrite = true;
      }
      usePoint = point(ref.file, ["literal", canonicalValue]);
    } else {
      if (ref.source !== canonicalValue) {
        const parent = location(rows.get(ref.file)!, ref.path.slice(0, -1).map(String));
        parent[String(ref.path.at(-1)!)] = canonicalValue;
        didRewrite = true;
      }
      usePoint = point(ref.file, ref.path);
    }
    claimedUsePoints.add(usePoint);
    const group = grouped.get(installation.instanceId) ?? { installation, scopes, members: new Set(), usePoints: [] };
    if (memberUse) group.members.add(memberUse);
    group.usePoints.push(usePoint);
    grouped.set(installation.instanceId, group);
  }

  const files: WorkspaceFile[] = didRewrite
    ? pack.files.map(file => {
      const row = rows.get(file.path);
      if (row) return { path: file.path, encoding: "utf8", content: canonicalJsonString(row) };
      const literals = scriptRewrites.get(file.path);
      return literals
        ? { path: file.path, encoding: "utf8", content: mapApplicationLiterals(decodeFileText(file), original => literals.get(original) ?? original) }
        : file;
    })
    : pack.files;
  const rewrittenSource = didRewrite ? parseApplicationSource(files) as PackageSource : pack.source;
  const instancesByMarketId = new Map<string, number>();
  for (const { installation } of grouped.values()) {
    instancesByMarketId.set(installation.id, (instancesByMarketId.get(installation.id) ?? 0) + 1);
  }
  const packageInputs: MarketPackageInput[] = [...grouped.values()].map(({ installation, scopes, members, usePoints }) => {
    const parsedVersion = semver.parse(installation.version);
    const key = instancesByMarketId.get(installation.id)! > 1
      ? inputKey("PACKAGE", installation.id, installation.instanceId)
      : inputKey("PACKAGE", installation.id);
    return {
      key,
      title: installation.title ?? installation.id,
      type: "package",
      id: installation.id,
      versionRange: `^${parsedVersion ? parsedVersion.version : installation.version}`,
      scopes: [...scopes],
      uses: [...members].sort(),
      required: true,
      usePoints,
    };
  });
  const siteInputs = applicationInputSlots({ files, source: rewrittenSource })
    .map(slot => ({ ...slot, usePoints: slot.usePoints.filter(use => !claimedUsePoints.has(use)) }))
    .filter(slot => slot.usePoints.length > 0);
  return { files, rewritten: didRewrite, inputs: [...packageInputs, ...siteInputs] };
}

export function validateApplicationProvides(pack: Pick<InspectedApplicationPackage, "source">, provides: readonly string[]): void {
  const owned = new Set(applicationProvidedMembers(pack.source));
  const seen = new Set<string>();
  for (const member of provides) {
    if (seen.has(member)) throw invalidInput(`Duplicate provided application member: ${member}`);
    if (!owned.has(member)) throw invalidInput(`Provided application member does not exist in package: ${member}`);
    seen.add(member);
  }
}

export function canDisableApplicationUsePoint(location: string): boolean {
  const [file, pointer] = location.split("#");
  return /^projections\/[^/]+\.json$/u.test(file) &&
      (pointer.startsWith("/operations/") || pointer.startsWith("/data/") || pointer === "/componentId" || pointer === "/metricId") ||
    /^panels\/[^/]+\/panel\.json$/u.test(file) && /^\/manifest\/members\/[^/]+\/target\/projectionId$/u.test(pointer);
}

export function validateApplicationInputs(pack: InspectedApplicationPackage, declared: MarketManifest["inputs"]): void {
  const slots = applicationInputSlots(pack);
  const inputs = new Map(declared.map(input => [input.key, input]));
  const covered = new Set(declared.flatMap(input => input.usePoints));
  for (const slot of slots) {
    const input = inputs.get(slot.key);
    if (input?.type === "site" && (input.inputType !== slot.inputType ||
        input.constraints.sourceId !== slot.constraints.sourceId || input.constraints.objectType !== slot.constraints.objectType)) {
      throw invalidInput(`Input ${input.key} does not describe its application reference`);
    }
    if (slot.usePoints.some(use => !covered.has(use))) {
      throw invalidInput(`External application reference has no input declaration: ${slot.usePoints[0]}`);
    }
  }
  const referenceSlots = new Map(slots.flatMap(slot => slot.usePoints.map(use => [use, slot] as const)));
  const assigned = new Set<string>();
  for (const input of declared) {
    const packageKind = input.type === "package" ? marketKindOf(input.id) : undefined;
    for (const use of input.usePoints) {
      const slot = referenceSlots.get(use);
      if (!slot || assigned.has(use)) throw invalidInput(`Invalid or duplicate use point: ${use}`);
      if (input.type === "site" && (input.inputType !== slot.inputType ||
          input.constraints.sourceId !== slot.constraints.sourceId ||
          input.constraints.objectType !== slot.constraints.objectType)) {
        throw invalidInput(`The input does not match the declared reference: ${use}`);
      }
      if (input.type === "package") {
        if (packageKind === "application") {
          if (slot.inputType !== "PANEL" && slot.inputType !== "PROJECTION") {
            throw invalidInput(`An application package can only supply panel or projection references: ${use}`);
          }
          const memberId = String(slot.constraints.sourceId);
          if (!input.uses.includes(memberId)) {
            throw invalidInput(`Application dependency ${input.id} must declare member '${memberId}' in uses for ${use}`);
          }
        } else if (packageKind === "component-package") {
          if (slot.inputType !== "COMPONENT" && slot.inputType !== "COMPONENT_PACKAGE") {
            throw invalidInput(`A component package can only supply component or component package references: ${use}`);
          }
          if (slot.inputType === "COMPONENT") {
            const ref = parseComponentReference(String(slot.constraints.sourceId));
            if (ref.source !== "platform-package" && ref.source !== "domain-package") {
              throw invalidInput(`A component package can only supply packaged component references: ${use}`);
            }
            if (!input.uses.includes(ref.declarationId) && !input.uses.includes(ref.memberName)) {
              throw invalidInput(`Component package dependency ${input.id} must declare member '${ref.declarationId}' in uses for ${use}`);
            }
          }
        } else if (packageKind === "skill") {
          if (slot.inputType !== "SKILL") {
            throw invalidInput(`A skill package can only supply skill references: ${use}`);
          }
          const skillId = String(slot.constraints.sourceId);
          if (!input.uses.includes(skillId)) {
            throw invalidInput(`Skill dependency ${input.id} must declare skill '${skillId}' in uses for ${use}`);
          }
        } else {
          throw invalidInput(`A package cannot supply the application reference: ${use}`);
        }
      }
      if (!input.required && !input.disableWhenMissing?.includes(use)) {
        throw invalidInput(`Optional input must disable each affected reference: ${use}`);
      }
      assigned.add(use);
    }
    for (const location of input.disableWhenMissing ?? []) {
      if (!canDisableApplicationUsePoint(location)) {
        throw invalidInput(`Use point cannot be disabled by its application: ${location}`);
      }
    }
  }
}

function invalidInput(message: string): HttpError {
  return new HttpError(400, message, "MARKET_APPLICATION_INPUT_INVALID");
}

function tokens(path: string): string[] {
  return path.split("/").slice(1).map(token => token.replaceAll("~1", "/").replaceAll("~0", "~"));
}

function location(row: Row, path: readonly string[]): Row {
  let value = row;
  for (const name of path) {
    if (!Object.hasOwn(value, name) || value[name] === null || typeof value[name] !== "object") {
      throw invalidInput(`Unresolved application input path: /${path.map(pointerToken).join("/")}`);
    }
    value = value[name] as Row;
  }
  return value;
}

export function bindApplicationInputs(pack: InspectedApplicationPackage, declarations: MarketManifest["inputs"],
  bindings: Readonly<Record<string, MarketInputTarget>>, dependencies: ReadonlyMap<string, MarketInstallation>,
  ): WorkspaceFile[] {
  const rows = documents(pack.files);
  const referenceSlots = new Map(applicationInputSlots(pack).flatMap(slot => slot.usePoints.map(use => [use, slot] as const)));
  const scriptBindings = new Map<string, Map<string, string>>();
  const disabled = new Map<string, Set<string>>();
  const disabledOperations = new Map<string, Set<string>>();
  const disabledPlacements = new Map<string, Set<string>>();
  for (const input of declarations) {
    const binding = bindings[input.key];
    const dependency = input.type === "package" ? dependencies.get(input.key) : undefined;
    const packageKind = input.type === "package" ? marketKindOf(input.id) : undefined;
    for (const use of input.usePoints) {
      const [file, pointer] = use.split("#");
      if (!binding) {
        if (!input.disableWhenMissing?.includes(use)) continue;
        const path = tokens(pointer);
        const isOperation = path[0] === "operations";
        const data = isOperation ? disabledOperations : path[0] === "manifest" ? disabledPlacements : disabled;
        const key = isOperation ? `${file}#${path[1]}` : path[0] === "manifest" ? use : file;
        const reasons = data.get(key) ?? new Set<string>();
        reasons.add(input.key);
        data.set(key, reasons);
        continue;
      }
      const path = tokens(pointer);
      const resolveTarget = (current: string) => {
        if (input.type === "package") {
          if (!dependency) {
            throw new HttpError(
              409,
              `Missing installation record for package dependency ${input.id}`,
              "MARKET_DEPENDENCY_MISSING",
              { id: input.id },
            );
          }
          const slot = referenceSlots.get(use);
          if (packageKind === "application") {
            if (!slot || (slot.inputType !== "PANEL" && slot.inputType !== "PROJECTION")) {
              throw invalidInput(`An application package can only supply panel or projection references: ${use}`);
            }
            return resolveInstalledApplicationMember(dependency, slot.inputType, current);
          }
          if (packageKind === "component-package") {
            if (slot?.inputType === "COMPONENT_PACKAGE") {
              return resolveInstalledComponentPackageRoot(dependency);
            }
            if (slot?.inputType === "COMPONENT") {
              return resolveInstalledComponentMember(dependency, current);
            }
            throw invalidInput(`A component package can only supply component or component package references: ${use}`);
          }
          if (packageKind === "skill") {
            if (slot?.inputType !== "SKILL") {
              throw invalidInput(`A skill package can only supply skill references: ${use}`);
            }
            return resolveInstalledSkillMember(dependency, current);
          }
          throw invalidInput(`A package cannot supply the application reference: ${use}`);
        }
        return binding.id;
      };
      if (file.endsWith("/panel.mjs")) {
        const literals = scriptBindings.get(file) ?? new Map<string, string>();
        literals.set(path[1], resolveTarget(path[1]));
        scriptBindings.set(file, literals);
        continue;
      }
      const data = rows.get(file);
      if (!data) throw invalidInput(`Use point is not a structured application reference: ${use}`);
      const parent = location(data, path.slice(0, -1));
      const key = path.at(-1)!;
      if (typeof parent[key] !== "string") throw invalidInput(`Use point must address an identifier: ${use}`);
      parent[key] = resolveTarget(parent[key]);
    }
  }

  const disabledProjectionMessages = new Map<string, { key: string; inputs: ReadonlySet<string> }>();
  const inputNames = new Map(declarations.map(({ key, title, names }) => [key, { title, ...(names && { names }) }]));
  function preserveUnavailableBindings(source: Row, names: ReadonlyMap<string, string>) {
    const operations = object(source.operations) ?? {};
    const declarations = { ...object(source.marketInputNames) };
    for (const [operation, inputId] of names) {
      const { operation: _original, ...binding } = object(operations[operation])!;
      operations[operation] = { ...binding, unmappedInput: inputId };
      declarations[inputId] = inputNames.get(inputId)!;
    }
    return { ...(names.size > 0 && { operations, marketInputNames: declarations }) };
  }
  for (const [file, missing] of disabled) {
    const original = rows.get(file)!;
    const id = file.slice("projections/".length, -".json".length);
    const key = inputKey("MESSAGE", id);
    disabledProjectionMessages.set(id, { key, inputs: missing });
    const [unmappedInput] = missing;
    const unavailable = new Map(Object.keys(object(original.operations) ?? {}).map(name => [name, unmappedInput]));
    rows.set(file, { ...unavailableProjection(original, key), ...preserveUnavailableBindings(original, unavailable) });
  }
  for (const [use, missing] of disabledPlacements) {
    const [file, pointer] = use.split("#");
    const path = tokens(pointer);
    const member = location(rows.get(file)!, path.slice(0, 3));
    const id = inputKey("PLACEMENT", use);
    member.target = { projectionId: id };
    const key = inputKey("MESSAGE", id);
    disabledProjectionMessages.set(id, { key, inputs: missing });
    const projectionPath = `projections/${id}.json`;
    if (rows.has(projectionPath)) throw invalidInput(`Application already uses the reserved projection identifier: ${id}`);
    rows.set(projectionPath, unavailableProjection({ name: "Unavailable", description: "", visibility: "private" }, key));
  }
  for (const [use, missing] of disabledOperations) {
    const [file, operation] = use.split("#");
    if (disabled.has(file)) continue;
    const source = rows.get(file)!;
    const [unmappedInput] = missing;
    Object.assign(source, preserveUnavailableBindings(source, new Map([[operation, unmappedInput]])));
  }

  for (const [file, source] of rows) {
    if (!file.startsWith("panels/")) continue;
    const manifest = object(source.manifest)!;
    for (const member of Object.values(object(manifest.members) ?? {})) {
      const placement = object(member)!;
      const id = object(placement.target)?.projectionId;
      if (typeof id !== "string") continue;
      const disabledMessage = disabledProjectionMessages.get(id);
      if (disabledMessage) {
        const content = object(source.content) ?? {};
        const originalMessages = object(content.messages);
        const messages = { ...originalMessages };
        for (const locale of supportedLocales()) {
          const titles = [...disabledMessage.inputs].map(id => {
            const input = inputNames.get(id)!;
            return input.names?.[locale] ?? input.title;
          });
          const names = new Intl.ListFormat(locale).format(titles);
          messages[locale] = { ...object(originalMessages?.[locale]),
            [disabledMessage.key]: tForLocale(locale, "panels.market.missingInputs", { names }) };
        }
        source.content = { ...content, messages };
        delete placement.inputs;
        delete placement.outputs;
        delete placement.readOperationInputs;
        delete placement.operationDrafts;
      }
    }
  }
  const output: WorkspaceFile[] = pack.files.map(file => {
    const row = rows.get(file.path);
    if (row) {
      rows.delete(file.path);
      return { path: file.path, encoding: "utf8", content: canonicalJsonString(row) };
    }
    const literals = scriptBindings.get(file.path);
    return literals ? { path: file.path, encoding: "utf8",
      content: mapApplicationLiterals(decodeFileText(file), original => literals.get(original) ?? original) } : file;
  });
  for (const [path, row] of rows) output.push({ path, encoding: "utf8", content: canonicalJsonString(row) });
  return output;
}

function unavailableProjection(original: Row, textKey: string): Row {
  return {
    name: original.name, description: original.description, visibility: original.visibility,
    componentId: "@ontomato/sdk:InfoBanner", inputs: {}, outputs: {}, data: {},
    config: { tone: "warning", textKey },
  };
}
