import AdmZip from "adm-zip";
import { runtimeRelativePathSchema } from "@ontomato/contracts/agent-runtime-values";
import { MarketPackageError, type MarketPackage } from "./manifest";

export const JAVA_IDENTITY_API_VERSION = 1;
export const JAVA_IDENTITY_MANIFEST_HEADER = "OntoPlato-Identity-Api-Version";
export const JAVA_IDENTITY_SPI_RESOURCE = "META-INF/services/io.ontomato.dataengine.identity.spi.IdentityPlugin";

export const JAVA_ADAPTER_API_VERSION = 1;
export const JAVA_ADAPTER_MANIFEST_HEADER = "OntoPlato-Adapter-Api-Version";
export const JAVA_ADAPTER_SPI_RESOURCE = "META-INF/services/io.ontomato.dataengine.dataAdapter.DataAdapterProvider";

export const IDENTITY_PLUGIN_ID_RE = /^[a-z0-9][a-z0-9-]{1,62}$/u;
export const DATA_ADAPTER_DIR_RE = /^[a-z0-9][a-z0-9._-]{0,62}$/u;
const JAVA_FQCN_RE = /^[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*$/u;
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

export interface InspectedJavaPluginPackage {
  kind: JavaPluginMarketKind;
  pluginId: string;
  jarName: string;
  declaredApiVersion: string;
  expectedApiVersion: number;
  apiCompatible: boolean;
  implementationVersion?: string;
  providerClasses: readonly string[];
  jarFiles: readonly string[];
  exampleConfigYaml?: string;
  exampleEnvVars: readonly string[];
}

export interface InspectJavaPluginOptions {
  /** Whether to reject packages whose declared SPI API version differs from the current platform version. Defaults to true. */
  checkApiCompatibility?: boolean;
}

/**
 * Parses the main section of a JAR {@code META-INF/MANIFEST.MF} file, unfolding
 * RFC 822 / JAR-spec continuation lines (lines beginning with a single ASCII space).
 */
export function parseJarManifest(text: string): Map<string, string> {
  const normalized = text.replace(/\r\n/gu, "\n").replace(/\r/gu, "\n");
  const rawLines = normalized.split("\n");
  const unfolded: string[] = [];
  for (const line of rawLines) {
    if (line.length === 0) {
      // Main section ends at the first blank line.
      if (unfolded.length > 0) break;
      continue;
    }
    if (line.startsWith(" ")) {
      if (unfolded.length === 0) {
        throw new MarketPackageError("Invalid JAR manifest: unexpected continuation line");
      }
      unfolded[unfolded.length - 1] += line.slice(1);
    } else {
      unfolded.push(line);
    }
  }
  const headers = new Map<string, string>();
  for (const line of unfolded) {
    const colon = line.indexOf(":");
    if (colon <= 0) continue;
    const key = line.slice(0, colon).trim().toLowerCase();
    const value = line.slice(colon + 1).trim();
    if (key) headers.set(key, value);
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

function extractEnvVars(text: string): string[] {
  const vars = new Set<string>();
  for (const match of text.matchAll(ENV_PLACEHOLDER_RE)) {
    if (match[1]) vars.add(match[1]);
  }
  return [...vars];
}

function expectedContract(kind: JavaPluginMarketKind) {
  return kind === "identity-plugin"
    ? {
        label: "identity",
        expectedApiVersion: JAVA_IDENTITY_API_VERSION,
        manifestHeader: JAVA_IDENTITY_MANIFEST_HEADER,
        spiResource: JAVA_IDENTITY_SPI_RESOURCE,
      }
    : {
        label: "adapter",
        expectedApiVersion: JAVA_ADAPTER_API_VERSION,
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
 * Mirrors Java's {@code ExternalJarLoader} rules (directory layout, readable JARs, manifest SPI
 * API version header, SPI service declaration, provider bytecode presence, and path safety).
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
  const contract = expectedContract(kind);

  if (manifest.inputs.length > 0) {
    throw new MarketPackageError(
      `${kind === "identity-plugin" ? "Identity plugin" : "Data adapter"} packages cannot declare market inputs`,
    );
  }

  const pluginId = deriveJavaPluginId(manifest.id, kind);

  // Validate manifest.provides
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
      exampleConfigYaml = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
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
  let pluginJarName: string | undefined;
  let declaredApiVersion: string | undefined;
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
    const jarProviders: string[] = [];
    for (const entry of zip.getEntries()) {
      if (entry.isDirectory) continue;
      if (entry.entryName.endsWith(".class")) {
        allClassEntries.add(entry.entryName);
      } else if (entry.entryName === "META-INF/MANIFEST.MF") {
        const headers = parseJarManifest(entry.getData().toString("utf8"));
        const rawApi = headers.get(contract.manifestHeader.toLowerCase());
        if (rawApi !== undefined && rawApi.length > 0) jarDeclaredApi = rawApi;
        const rawImpl = headers.get("implementation-version");
        if (rawImpl !== undefined && rawImpl.length > 0) jarImplVersion = rawImpl;
      } else if (entry.entryName === contract.spiResource) {
        jarProviders.push(...parseSpiEntries(entry.getData().toString("utf8")));
      }
    }

    const isPluginJar = jarProviders.length > 0 || jarDeclaredApi !== undefined;
    if (!isPluginJar) continue;

    pluginJarName = jarName;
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
    declaredApiVersion = jarDeclaredApi;
    if (checkApiCompatibility && Number(jarDeclaredApi) !== contract.expectedApiVersion) {
      throw new MarketPackageError(
        `Incompatible ${contract.label} API version in '${jarName}': plugin declares ${jarDeclaredApi}, expected ${contract.expectedApiVersion}`,
      );
    }
    if (jarProviders.length === 0) {
      throw new MarketPackageError(
        `Plugin JAR '${jarName}' is missing ${contract.spiResource} entries`,
      );
    }
    providerClasses.push(...jarProviders);
  }

  if (!pluginJarName || !declaredApiVersion || providerClasses.length === 0) {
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
  for (const fqcn of providerClasses) {
    const classEntry = `${fqcn.replaceAll(".", "/")}.class`;
    if (!allClassEntries.has(classEntry)) {
      throw new MarketPackageError(`Declared SPI provider class '${fqcn}' was not found in plugin JARs`);
    }
  }

  return {
    kind,
    pluginId,
    jarName: pluginJarName,
    declaredApiVersion,
    expectedApiVersion: contract.expectedApiVersion,
    apiCompatible: Number(declaredApiVersion) === contract.expectedApiVersion,
    ...(implementationVersion && { implementationVersion }),
    providerClasses,
    jarFiles: topLevelJars.map(([name]) => name),
    ...(exampleConfigYaml !== undefined && { exampleConfigYaml }),
    exampleEnvVars: exampleConfigYaml ? extractEnvVars(exampleConfigYaml) : [],
  };
}
