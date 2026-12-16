import { createHash } from "node:crypto";
import type { MarketInputTarget } from "@ontomato/contracts/market";
import { parseComponentReference } from "@ontomato/contracts/component-reference";
import { type WorkspaceFile } from "@ontomato/contracts/workspaces";
import { supportedLocales, tForLocale } from "../../i18n";
import { HttpError } from "../../utils/errors";
import type { MarketManifest } from "../market/manifest";
import { mapApplicationLiterals, packageDependencies, type InspectedApplicationPackage, type PackageDependency } from "./application-package";
import { canonicalJsonString, decodeFileText } from "./source-codec";

type Segment = string | number;
type Row = Record<string, unknown>;
type SiteInput = Extract<MarketManifest["inputs"][number], { type: "site" }>;
interface SiteReference {
  type: PackageDependency["kind"] | "FIELD";
  source: string;
  file: string;
  path: Segment[];
  objectType?: string;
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

function references(pack: Pick<InspectedApplicationPackage, "files" | "source">): SiteReference[] {
  const deps = packageDependencies(pack.source).filter(dep => !builtIn(dep));
  const byId = new Map<string, PackageDependency[]>();
  for (const dep of deps) byId.set(dep.id, [...(byId.get(dep.id) ?? []), dep]);
  const refs: SiteReference[] = [];
  for (const [file, root] of documents(pack.files)) {
    const data = object(root.data);
    const sourceTypes = new Set(Object.values(data ?? {}).flatMap(value => {
      const datum = object(value);
      const source = object(datum?.source);
      const type = object(source?.type)?.id ?? object(object(source?.object)?.literal)?.className;
      return typeof type === "string" && !type.startsWith("platform:") ? [type] : [];
    }));
    const [objectType] = sourceTypes;
    function visit(value: unknown, path: Segment[], parents: Row[]) {
      if (typeof value === "string") {
        for (const dep of byId.get(value) ?? []) {
          if (referenceKey(dep.kind, path, parents)) refs.push({ type: dep.kind, source: value, file, path });
        }
        if (sourceTypes.size === 1 && objectType && (path.at(-1) === "field" || path.at(-1) === "rowField" ||
            path.includes("params") && (path.includes("fields") || path.includes("sort") || path.includes("filters")))) {
          refs.push({ type: "FIELD", source: value, file, path, objectType });
        }
        return;
      }
      if (Array.isArray(value)) {
        value.forEach((child, index) => visit(child, [...path, index], parents));
      } else if (object(value)) {
        const row = value as Row;
        if (path[0] === "delivery" && path[1] === "skills") {
          const dependency = byId.get(JSON.stringify(row))?.find(dep => dep.kind === "SKILL");
          const name = row.id ?? row.name;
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
    for (const use of input.usePoints) {
      const slot = referenceSlots.get(use);
      if (!slot || assigned.has(use)) throw invalidInput(`Invalid or duplicate use point: ${use}`);
      if (input.type === "site" && (input.inputType !== slot.inputType ||
          input.constraints.sourceId !== slot.constraints.sourceId ||
          input.constraints.objectType !== slot.constraints.objectType)) {
        throw invalidInput(`The input does not match the declared reference: ${use}`);
      }
      if (input.type === "package" && !["COMPONENT", "COMPONENT_PACKAGE", "SKILL", "PANEL", "PROJECTION"].includes(slot.inputType)) {
        throw invalidInput(`A package cannot supply the application reference: ${use}`);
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
  bindings: Readonly<Record<string, MarketInputTarget>>, nativeDependencies: ReadonlyMap<string, string>,
  ): WorkspaceFile[] {
  const rows = documents(pack.files);
  const scriptBindings = new Map<string, Map<string, string>>();
  const disabled = new Map<string, Set<string>>();
  const disabledOperations = new Map<string, Set<string>>();
  const disabledPlacements = new Map<string, Set<string>>();
  for (const input of declarations) {
    const binding = bindings[input.key];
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
      const nativeTarget = nativeDependencies.get(input.key) ?? binding.id;
      if (file.endsWith("/panel.mjs")) {
        const literals = scriptBindings.get(file) ?? new Map<string, string>();
        literals.set(path[1], nativeTarget);
        scriptBindings.set(file, literals);
        continue;
      }
      const data = rows.get(file);
      if (!data) throw invalidInput(`Use point is not a structured application reference: ${use}`);
      const parent = location(data, path.slice(0, -1));
      const key = path.at(-1)!;
      if (typeof parent[key] !== "string") throw invalidInput(`Use point must address an identifier: ${use}`);
      let target = nativeTarget;
      if (input.type === "package" && path.at(-1) === "componentId") {
        const component = parseComponentReference(parent[key]);
        if (component.source === "domain-package" || component.source === "platform-package") {
          target = `${target}:${component.memberName}`;
        }
      }
      parent[key] = target;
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
