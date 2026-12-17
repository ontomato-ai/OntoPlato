import AdmZip from "adm-zip";
import { runtimeRelativePathSchema } from "@ontomato/contracts/agent-runtime-values";
import { MarketPackageError, type MarketPackage } from "./manifest";

export const JAVA_IDENTITY_API_VERSION = 1;
export const JAVA_IDENTITY_MANIFEST_HEADER = "OntoPlato-Identity-Api-Version";
export const JAVA_IDENTITY_SPI_RESOURCE = "META-INF/services/io.ontomato.dataengine.identity.spi.IdentityPlugin";

export const JAVA_ADAPTER_API_VERSION = 1;
export const JAVA_ADAPTER_MANIFEST_HEADER = "OntoPlato-Adapter-Api-Version";
export const JAVA_ADAPTER_TYPES_MANIFEST_HEADER = "OntoPlato-Adapter-Types";
export const JAVA_ADAPTER_SPI_RESOURCE = "META-INF/services/io.ontomato.dataengine.dataAdapter.DataAdapterProvider";

export const IDENTITY_PLUGIN_ID_RE = /^[a-z0-9][a-z0-9-]{1,62}$/u;
export const DATA_ADAPTER_DIR_RE = /^[a-z0-9][a-z0-9._-]{0,62}$/u;
// Aligns with Java identifier character classes (letters, currency symbols, connecting punctuation, digits, combining marks).
const JAVA_IDENT_START = String.raw`[\p{Lu}\p{Ll}\p{Lt}\p{Lm}\p{Lo}\p{Nl}\p{Sc}\p{Pc}]`;
const JAVA_IDENT_PART = String.raw`[\p{Lu}\p{Ll}\p{Lt}\p{Lm}\p{Lo}\p{Nl}\p{Nd}\p{Mn}\p{Mc}\p{Sc}\p{Pc}]`;
const JAVA_FQCN_RE = new RegExp(`^${JAVA_IDENT_START}${JAVA_IDENT_PART}*(?:\\.${JAVA_IDENT_START}${JAVA_IDENT_PART}*)*$`, "u");
const MANIFEST_HEADER_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9_-]*$/u;
const POSITIVE_INT_RE = /^[1-9]\d*$/u;
const ENV_PLACEHOLDER_RE = /\$\{([A-Z_][A-Z0-9_]*)\}/gu;
const IDENTITY_CAPABILITIES = new Set(["password", "redirect", "directory"]);
const IDENTITY_EXAMPLE_FILES = [
  "identity-plugins.example.yaml",
  "identity-plugins.example.yml",
  "plugin-config.example.yaml",
  "plugin-config.example.yml",
];

export type JavaPluginMarketKind = "identity-plugin" | "data-adapter";

export interface InspectedJavaPluginJar {
  jarName: string;
  declaredApiVersion: string;
  expectedApiVersion: number;
  apiCompatible: boolean;
  implementationVersion?: string;
  providerClasses: readonly string[];
  declaredAdapterTypes: readonly string[];
}

export interface InspectedJavaPluginPackage {
  kind: JavaPluginMarketKind;
  pluginId: string;
  jarName: string;
  declaredApiVersion: string;
  expectedApiVersion: number;
  apiCompatible: boolean;
  implementationVersion?: string;
  providerClasses: readonly string[];
  declaredAdapterTypes?: readonly string[];
  pluginJars: readonly InspectedJavaPluginJar[];
  jarFiles: readonly string[];
  exampleConfigYaml?: string;
  exampleEnvVars: readonly string[];
}

export interface InspectJavaPluginOptions {
  /** Whether to reject packages whose declared SPI API version differs from the expected version. Defaults to true. */
  checkApiCompatibility?: boolean;
  /** Optional target SPI API version to compare each plugin JAR against (defaults to the current platform version). */
  expectedApiVersion?: number;
}

const CR = 0x0d;
const LF = 0x0a;
const SPACE = 0x20;
const utf8Decoder = new TextDecoder("utf-8", { fatal: true });

function concatByteChunks(chunks: readonly Uint8Array[]): Uint8Array {
  if (chunks.length === 1) return chunks[0]!;
  let total = 0;
  for (const chunk of chunks) total += chunk.byteLength;
  const out = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    out.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return out;
}

/**
 * Parses the main section of a JAR {@code META-INF/MANIFEST.MF} file.
 *
 * <p>Unfolds RFC 822 / JAR continuation lines (CRLF/LF/CR followed by a single ASCII space)
 * at the raw byte level BEFORE UTF-8 decoding so 72-byte line wraps splitting multi-byte UTF-8
 * codepoints are reassembled without corruption. Enforces JAR manifest {@code Name: value}
 * syntax (colon followed by a space).</p>
 */
export function parseJarManifest(input: Uint8Array | string): Map<string, string> {
  const bytes = typeof input === "string" ? Buffer.from(input, "utf8") : input;
  const unfoldedByteLines: Uint8Array[][] = [];
  let pos = 0;
  while (pos < bytes.byteLength) {
    const lineStart = pos;
    while (pos < bytes.byteLength && bytes[pos] !== CR && bytes[pos] !== LF) {
      pos++;
    }
    const lineEnd = pos;
    if (pos < bytes.byteLength) {
      if (bytes[pos] === CR && pos + 1 < bytes.byteLength && bytes[pos + 1] === LF) {
        pos += 2;
      } else {
        pos += 1;
      }
    }
    if (lineEnd === lineStart) {
      // Main section ends at the first blank line after headers have begun.
      if (unfoldedByteLines.length > 0) break;
      continue;
    }
    const lineBytes = bytes.subarray(lineStart, lineEnd);
    if (lineBytes[0] === SPACE) {
      if (unfoldedByteLines.length === 0) {
        throw new MarketPackageError("Invalid JAR manifest: unexpected continuation line");
      }
      unfoldedByteLines[unfoldedByteLines.length - 1]!.push(lineBytes.subarray(1));
    } else {
      unfoldedByteLines.push([lineBytes]);
    }
  }

  const headers = new Map<string, string>();
  for (const chunks of unfoldedByteLines) {
    let line: string;
    try {
      line = utf8Decoder.decode(concatByteChunks(chunks));
    } catch (error) {
      throw new MarketPackageError("Invalid JAR manifest: malformed UTF-8 sequence", { cause: error });
    }
    const colon = line.indexOf(":");
    if (colon <= 0 || line[colon + 1] !== " ") {
      throw new MarketPackageError(`Invalid JAR manifest header line (expected 'Name: value'): '${line}'`);
    }
    const rawName = line.slice(0, colon);
    if (!MANIFEST_HEADER_NAME_RE.test(rawName)) {
      throw new MarketPackageError(`Invalid JAR manifest header name: '${rawName}'`);
    }
    const key = rawName.toLowerCase();
    const value = line.slice(colon + 2).trim();
    headers.set(key, value);
  }
  return headers;
}

function parseSpiEntries(text: string): string[] {
  const providers: string[] = [];
  for (const rawLine of text.replace(/\r\n/gu, "\n").replace(/\r/gu, "\n").split("\n")) {
    const comment = rawLine.indexOf("#");
    const line = (comment >= 0 ? rawLine.slice(0, comment) : rawLine).trim();
    if (!line) continue;
    if (!JAVA_FQCN_RE.test(line)) {
      throw new MarketPackageError(`Invalid Java SPI provider class name: ${line}`);
    }
    providers.push(line);
  }
  return providers;
}

function parseAdapterTypesHeader(jarName: string, raw: string): string[] {
  const tokens = raw.split(",");
  const seen = new Set<string>();
  const types: string[] = [];
  for (const token of tokens) {
    const trimmed = token.trim();
    if (!trimmed) {
      throw new MarketPackageError(
        `Plugin JAR '${jarName}' declares an empty entry in ${JAVA_ADAPTER_TYPES_MANIFEST_HEADER}`,
      );
    }
    if (/\s/u.test(trimmed)) {
      throw new MarketPackageError(
        `Plugin JAR '${jarName}' declares invalid adapter type '${trimmed}' in ${JAVA_ADAPTER_TYPES_MANIFEST_HEADER}`,
      );
    }
    if (trimmed === "multi") {
      throw new MarketPackageError(
        `Plugin JAR '${jarName}' cannot declare reserved built-in type 'multi' in ${JAVA_ADAPTER_TYPES_MANIFEST_HEADER}`,
      );
    }
    if (seen.has(trimmed)) {
      throw new MarketPackageError(
        `Plugin JAR '${jarName}' declares duplicate adapter type '${trimmed}' in ${JAVA_ADAPTER_TYPES_MANIFEST_HEADER}`,
      );
    }
    seen.add(trimmed);
    types.push(trimmed);
  }
  return types;
}

function extractEnvVars(text: string): string[] {
  const vars = new Set<string>();
  for (const match of text.matchAll(ENV_PLACEHOLDER_RE)) {
    if (match[1]) vars.add(match[1]);
  }
  return [...vars];
}

function expectedContract(kind: JavaPluginMarketKind, expectedApiOverride?: number) {
  return kind === "identity-plugin"
    ? {
        label: "identity",
        expectedApiVersion: expectedApiOverride ?? JAVA_IDENTITY_API_VERSION,
        manifestHeader: JAVA_IDENTITY_MANIFEST_HEADER,
        spiResource: JAVA_IDENTITY_SPI_RESOURCE,
      }
    : {
        label: "adapter",
        expectedApiVersion: expectedApiOverride ?? JAVA_ADAPTER_API_VERSION,
        manifestHeader: JAVA_ADAPTER_MANIFEST_HEADER,
        spiResource: JAVA_ADAPTER_SPI_RESOURCE,
      };
}

export function deriveJavaPluginId(marketId: string, kind: JavaPluginMarketKind): string {
  const parts = marketId.split(":");
  const name = parts.length === 3 ? parts[2]! : "";
  if (kind === "identity-plugin") {
    if (!IDENTITY_PLUGIN_ID_RE.test(name)) {
      throw new MarketPackageError(
        `Identity plugin package name '${name}' must match ${IDENTITY_PLUGIN_ID_RE.source}`,
      );
    }
    return name;
  }
  if (!DATA_ADAPTER_DIR_RE.test(name) || name.includes("..")) {
    throw new MarketPackageError(
      `Data adapter package name '${name}' must match ${DATA_ADAPTER_DIR_RE.source} without '..'`,
    );
  }
  return name;
}

/**
 * Offline validation of an {@code identity-plugin} or {@code data-adapter} market package.
 * Mirrors Java's {@code ExternalJarLoader} rules (directory layout, readable JARs, per-JAR manifest
 * SPI API version header, SPI service declaration, static adapter type parity, provider bytecode
 * presence, and path safety).
 */
export function inspectJavaPluginPackage(
  pack: MarketPackage,
  options: InspectJavaPluginOptions = {},
): InspectedJavaPluginPackage {
  const { manifest, files } = pack;
  if (manifest.kind !== "identity-plugin" && manifest.kind !== "data-adapter") {
    throw new MarketPackageError(`Expected a Java plugin package, got ${manifest.kind}`);
  }
  const kind: JavaPluginMarketKind = manifest.kind;
  const checkApiCompatibility = options.checkApiCompatibility ?? true;
  const contract = expectedContract(kind, options.expectedApiVersion);

  if (manifest.inputs.length > 0) {
    throw new MarketPackageError(
      `${kind === "identity-plugin" ? "Identity plugin" : "Data adapter"} packages cannot declare market inputs`,
    );
  }

  const pluginId = deriveJavaPluginId(manifest.id, kind);

  // Validate manifest.provides (required non-empty for data-adapter packages).
  if (kind === "data-adapter" && manifest.provides.length === 0) {
    throw new MarketPackageError("Data adapter package must declare at least one adapter type in manifest provides");
  }
  const seenProvides = new Set<string>();
  for (const item of manifest.provides) {
    if (seenProvides.has(item)) {
      throw new MarketPackageError(`Duplicate provided entry in manifest: ${item}`);
    }
    seenProvides.add(item);
    if (kind === "identity-plugin") {
      if (!IDENTITY_CAPABILITIES.has(item) && item !== pluginId) {
        throw new MarketPackageError(
          `Identity plugin provides entry '${item}' must be a capability (password, redirect, directory) or plugin ID '${pluginId}'`,
        );
      }
    } else {
      if (item === "multi") {
        throw new MarketPackageError("Data adapter package cannot provide reserved built-in type 'multi'");
      }
      if (/\s/u.test(item)) {
        throw new MarketPackageError(`Invalid data adapter type in provides: '${item}'`);
      }
    }
  }

  if (files.size === 0) {
    throw new MarketPackageError("Java plugin package payload is empty");
  }

  const topLevelJars: Array<[string, Uint8Array]> = [];
  let exampleConfigYaml: string | undefined;
  for (const [filePath, bytes] of files) {
    if (!runtimeRelativePathSchema.safeParse(filePath).success) {
      throw new MarketPackageError(`Invalid file path in plugin package: ${filePath}`);
    }
    const baseName = filePath.split("/").at(-1) ?? "";
    if (baseName.startsWith("._")) {
      throw new MarketPackageError(`AppleDouble metadata file is not allowed in plugin package: ${filePath}`);
    }
    if (!filePath.includes("/") && filePath.toLowerCase().endsWith(".jar")) {
      topLevelJars.push([filePath, bytes]);
    }
    if (kind === "identity-plugin" && !filePath.includes("/") && IDENTITY_EXAMPLE_FILES.includes(filePath)) {
      exampleConfigYaml = utf8Decoder.decode(bytes);
    }
  }

  topLevelJars.sort(([left], [right]) => left.localeCompare(right));
  if (topLevelJars.length === 0) {
    throw new MarketPackageError(
      "Java plugin package must contain at least one .jar file at the plugin directory root",
    );
  }

  const allClassEntries = new Set<string>();
  const providerClasses: string[] = [];
  const declaredAdapterTypesSet = new Set<string>();
  const pluginJars: InspectedJavaPluginJar[] = [];
  let implementationVersion: string | undefined;

  for (const [jarName, bytes] of topLevelJars) {
    let zip: AdmZip;
    try {
      zip = new AdmZip(Buffer.from(bytes));
    } catch (error) {
      throw new MarketPackageError(`Unreadable JAR archive '${jarName}'`, { cause: error });
    }

    let jarDeclaredApi: string | undefined;
    let jarImplVersion: string | undefined;
    let jarDeclaredAdapterTypes: string[] = [];
    const jarProviders: string[] = [];
    for (const entry of zip.getEntries()) {
      if (entry.isDirectory) continue;
      if (entry.entryName.endsWith(".class")) {
        allClassEntries.add(entry.entryName);
      } else if (entry.entryName === "META-INF/MANIFEST.MF") {
        const headers = parseJarManifest(entry.getData());
        const rawApi = headers.get(contract.manifestHeader.toLowerCase());
        if (rawApi !== undefined && rawApi.length > 0) jarDeclaredApi = rawApi;
        const rawImpl = headers.get("implementation-version");
        if (rawImpl !== undefined && rawImpl.length > 0) jarImplVersion = rawImpl;
        if (kind === "data-adapter") {
          const rawTypes = headers.get(JAVA_ADAPTER_TYPES_MANIFEST_HEADER.toLowerCase());
          if (rawTypes !== undefined && rawTypes.length > 0) {
            jarDeclaredAdapterTypes = parseAdapterTypesHeader(jarName, rawTypes);
          }
        }
      } else if (entry.entryName === contract.spiResource) {
        jarProviders.push(...parseSpiEntries(entry.getData().toString("utf8")));
      }
    }

    const isPluginJar = jarProviders.length > 0 || jarDeclaredApi !== undefined || jarDeclaredAdapterTypes.length > 0;
    if (!isPluginJar) continue;

    if (jarImplVersion) implementationVersion = jarImplVersion;
    if (!jarDeclaredApi) {
      throw new MarketPackageError(
        `Plugin JAR '${jarName}' is missing required manifest header ${contract.manifestHeader}`,
      );
    }
    if (!POSITIVE_INT_RE.test(jarDeclaredApi)) {
      throw new MarketPackageError(
        `Plugin JAR '${jarName}' declares invalid ${contract.manifestHeader}: '${jarDeclaredApi}'`,
      );
    }
    const jarApiCompatible = Number(jarDeclaredApi) === contract.expectedApiVersion;
    if (checkApiCompatibility && !jarApiCompatible) {
      throw new MarketPackageError(
        `Incompatible ${contract.label} API version in '${jarName}': plugin declares ${jarDeclaredApi}, expected ${contract.expectedApiVersion}`,
      );
    }
    if (jarProviders.length === 0) {
      throw new MarketPackageError(
        `Plugin JAR '${jarName}' is missing ${contract.spiResource} entries`,
      );
    }
    pluginJars.push({
      jarName,
      declaredApiVersion: jarDeclaredApi,
      expectedApiVersion: contract.expectedApiVersion,
      apiCompatible: jarApiCompatible,
      ...(jarImplVersion && { implementationVersion: jarImplVersion }),
      providerClasses: jarProviders,
      declaredAdapterTypes: jarDeclaredAdapterTypes,
    });
    providerClasses.push(...jarProviders);
    for (const type of jarDeclaredAdapterTypes) {
      if (declaredAdapterTypesSet.has(type)) {
        throw new MarketPackageError(
          `Duplicate adapter type '${type}' declared across plugin JARs in ${JAVA_ADAPTER_TYPES_MANIFEST_HEADER}`,
        );
      }
      declaredAdapterTypesSet.add(type);
    }
  }

  if (pluginJars.length === 0 || providerClasses.length === 0) {
    throw new MarketPackageError(
      `No ${contract.label} plugin JAR declaring ${contract.manifestHeader} and ${contract.spiResource} found at package root`,
    );
  }

  const uniqueProviders = new Set(providerClasses);
  if (uniqueProviders.size !== providerClasses.length) {
    throw new MarketPackageError(`Duplicate SPI provider class declared in ${contract.spiResource}`);
  }
  if (kind === "identity-plugin" && providerClasses.length !== 1) {
    throw new MarketPackageError(
      `Identity plugin must declare exactly one SPI provider in ${contract.spiResource}, found ${providerClasses.length}`,
    );
  }
  if (kind === "data-adapter" && declaredAdapterTypesSet.size > 0) {
    const manifestProvidesSet = new Set(manifest.provides);
    const sameSize = manifestProvidesSet.size === declaredAdapterTypesSet.size;
    const allMatch = sameSize && [...declaredAdapterTypesSet].every(item => manifestProvidesSet.has(item));
    if (!allMatch) {
      throw new MarketPackageError(
        `Declared manifest provides [${manifest.provides.join(", ")}] do not match JAR ${JAVA_ADAPTER_TYPES_MANIFEST_HEADER} [${[...declaredAdapterTypesSet].join(", ")}]`,
      );
    }
  }
  for (const fqcn of providerClasses) {
    const classEntry = `${fqcn.replaceAll(".", "/")}.class`;
    if (!allClassEntries.has(classEntry)) {
      throw new MarketPackageError(`Declared SPI provider class '${fqcn}' was not found in plugin JARs`);
    }
  }

  // Never let a later compatible JAR mask an earlier incompatible JAR.
  const firstIncompatible = pluginJars.find(jar => !jar.apiCompatible);
  const representative = firstIncompatible ?? pluginJars[0]!;

  return {
    kind,
    pluginId,
    jarName: representative.jarName,
    declaredApiVersion: representative.declaredApiVersion,
    expectedApiVersion: contract.expectedApiVersion,
    apiCompatible: firstIncompatible === undefined,
    ...(implementationVersion && { implementationVersion }),
    providerClasses,
    ...(declaredAdapterTypesSet.size > 0 && { declaredAdapterTypes: [...declaredAdapterTypesSet] }),
    pluginJars,
    jarFiles: topLevelJars.map(([name]) => name),
    ...(exampleConfigYaml !== undefined && { exampleConfigYaml }),
    exampleEnvVars: exampleConfigYaml ? extractEnvVars(exampleConfigYaml) : [],
  };
}
