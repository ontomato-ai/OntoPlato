import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import AdmZip from "adm-zip";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  JAVA_DATA_ADAPTER_MARKET_PATHS,
  JAVA_IDENTITY_PLUGIN_MARKET_PATHS,
} from "@ontomato/contracts/java-plugins";
import {
  marketPlatformUpgradePreflightResponseSchema,
  type MarketInstallation,
} from "@ontomato/contracts/market";
import { marketCatalogMessages } from "../../../i18n/locales/market-catalog";
import { BackendResponseError } from "../../../utils/backend-client";
import { HttpError } from "../../../utils/errors";
import { createMarketPackage, readMarketPackage, type MarketIndex } from "../manifest";
import {
  inspectJavaPluginPackage,
  JAVA_ADAPTER_MANIFEST_HEADER,
  JAVA_ADAPTER_SPI_RESOURCE,
  JAVA_ADAPTER_TYPES_MANIFEST_HEADER,
  JAVA_IDENTITY_MANIFEST_HEADER,
  JAVA_IDENTITY_SPI_RESOURCE,
  parseJarManifest,
} from "../java-plugin-package";
import { z } from "zod";
import { diskPluginInstanceId } from "../disk-plugin-id";
import {
  dataAdapterMarketOwner,
  identityPluginMarketOwner,
  JAVA_PLUGIN_MAX_PACKAGE_BYTES,
  readJavaPluginDiskAndRuntime,
  setJavaPluginMaxPackageBytesForTest,
  synthesizeDiskPluginInstallation,
} from "../java-plugin-owners";
import { stageMarketSource } from "../publishing";
import { runPlatformUpgradePreflight } from "../upgrade-preflight";

const mocks = vi.hoisted(() => ({
  postStorage: vi.fn(),
}));

vi.mock("../../../infrastructure/product-storage-client", () => ({
  postStorage: mocks.postStorage,
  getStoredProducts: vi.fn(),
  readStoredProductUsedBy: vi.fn(),
  evictProductStorageCacheEntry: vi.fn(),
  parseProductStorageConflict: () => undefined,
}));

vi.mock("../../../content/build-info", () => ({
  readBuildInfo: () => ({ version: "5.1.0-dev.1", sources: [] }),
}));

const maintainer = { name: "Platform Team", contact: "https://example.com" };
const superCredentials = { token: "super-token", locale: "en" };
const deploymentActor = {
  userId: "superAdmin",
  credentials: superCredentials,
  scope: { kind: "deployment" as const },
};

function buildJar(options: {
  manifestLines: string[];
  spiResource?: string;
  providers?: string[];
  classNames?: string[];
  extraEntries?: Record<string, string>;
}): Buffer {
  const zip = new AdmZip();
  zip.addFile("META-INF/MANIFEST.MF", Buffer.from(["Manifest-Version: 1.0", ...options.manifestLines, ""].join("\r\n")));
  if (options.spiResource && options.providers) {
    zip.addFile(options.spiResource, Buffer.from(options.providers.join("\n") + "\n"));
  }
  for (const fqcn of options.classNames ?? options.providers ?? []) {
    zip.addFile(`${fqcn.replaceAll(".", "/")}.class`, Buffer.from("CAFEBABE"));
  }
  for (const [entry, content] of Object.entries(options.extraEntries ?? {})) {
    zip.addFile(entry, Buffer.from(content));
  }
  return zip.toBuffer();
}

function buildIdentityPluginMarketZip(options: {
  pluginId?: string;
  version?: string;
  apiVersion?: string;
  platformRange?: string;
  provides?: string[];
  exampleYaml?: string;
} = {}) {
  const pluginId = options.pluginId ?? "standard-ldap";
  const version = options.version ?? "1.0.0";
  const apiVersion = options.apiVersion ?? "1";
  const jar = buildJar({
    manifestLines: [
      `${JAVA_IDENTITY_MANIFEST_HEADER}: ${apiVersion}`,
      `Implementation-Version: ${version}`,
    ],
    spiResource: JAVA_IDENTITY_SPI_RESOURCE,
    providers: ["com.example.ldap.StandardLdapPlugin"],
  });
  const files = new Map<string, Uint8Array>([
    [`${pluginId}.jar`, jar],
    ...(options.exampleYaml ? [["identity-plugins.example.yaml", Buffer.from(options.exampleYaml)] as const] : []),
  ]);
  const bytes = createMarketPackage(files, {
    id: `example:identity-plugin:${pluginId}`,
    kind: "identity-plugin",
    version,
    platformRange: options.platformRange ?? "^5.0.0",
    title: "Standard LDAP",
    description: "Enterprise LDAP authentication plugin",
    provides: options.provides ?? ["password"],
    inputs: [],
    maintainer,
  }, "public");
  return { bytes, pack: readMarketPackage(bytes), jar };
}

function buildDataAdapterMarketZip(options: {
  pluginDir?: string;
  version?: string;
  apiVersion?: string;
  platformRange?: string;
  provides?: string[];
} = {}) {
  const pluginDir = options.pluginDir ?? "dm";
  const version = options.version ?? "1.0.0";
  const apiVersion = options.apiVersion ?? "1";
  const jar = buildJar({
    manifestLines: [
      `${JAVA_ADAPTER_MANIFEST_HEADER}: ${apiVersion}`,
      `Implementation-Version: ${version}`,
    ],
    spiResource: JAVA_ADAPTER_SPI_RESOURCE,
    providers: ["com.example.dm.DmAdapterProvider"],
  });
  const driverJar = buildJar({
    manifestLines: ["Implementation-Version: 8.1.0"],
    extraEntries: { "META-INF/services/java.sql.Driver": "dm.jdbc.driver.DmDriver\n" },
  });
  const files = new Map<string, Uint8Array>([
    [`${pluginDir}-adapter.jar`, jar],
    ["dm-jdbc-driver.jar", driverJar],
  ]);
  const bytes = createMarketPackage(files, {
    id: `example:data-adapter:${pluginDir}`,
    kind: "data-adapter",
    version,
    platformRange: options.platformRange ?? "^5.0.0",
    title: "Dameng Data Adapter",
    description: "External Dameng JDBC adapter",
    provides: options.provides ?? [pluginDir],
    inputs: [],
    maintainer,
  }, "public");
  return { bytes, pack: readMarketPackage(bytes), jar, driverJar };
}

describe("Java plugin market offline validation, staging, owners, runtime facts, and upgrade preflight", () => {
  const tempDirs: string[] = [];

  beforeEach(() => {
    mocks.postStorage.mockReset();
  });

  afterEach(async () => {
    while (tempDirs.length) {
      await rm(tempDirs.pop()!, { recursive: true, force: true });
    }
  });

  async function makeTempDir(): Promise<string> {
    const dir = await mkdtemp(join(tmpdir(), "ontoplato-java-plugins-"));
    tempDirs.push(dir);
    return dir;
  }

  it("parses JAR manifests with RFC 822 line continuations and validates identity-plugin and data-adapter ZIPs offline", () => {
    const headers = parseJarManifest(
      "Manifest-Version: 1.0\r\nOntoPlato-Identity-Api-Version: 1\r\nImplementation-Title: Very Long\r\n  Plugin Title\r\n\r\nName: ignored\r\n",
    );
    expect(headers.get("ontoplato-identity-api-version")).toBe("1");
    expect(headers.get("implementation-title")).toBe("Very Long Plugin Title");

    // P2-1: Multi-byte UTF-8 character split across RFC 822 / 72-byte continuation line unfolds losslessly at byte level
    const utf8Char = Buffer.from("达", "utf8"); // 3 bytes: e8 be be
    const splitManifest = Buffer.concat([
      Buffer.from("Manifest-Version: 1.0\r\nImplementation-Title: Adapter ", "ascii"),
      utf8Char.subarray(0, 2),
      Buffer.from("\r\n ", "ascii"),
      utf8Char.subarray(2),
      Buffer.from("梦\r\n", "utf8"),
    ]);
    expect(parseJarManifest(splitManifest).get("implementation-title")).toBe("Adapter 达梦");

    // P2-1: Reject malformed manifest header missing space after colon (aligns with Java Manifest spec)
    expect(() => parseJarManifest("Manifest-Version: 1.0\r\nOntoPlato-Identity-Api-Version:1\r\n"))
      .toThrow(/Invalid JAR manifest header line/);

    // P2-1: Accept valid Unicode Java identifier characters in SPI class name while rejecting invalid ones
    const unicodeJar = buildJar({
      manifestLines: [`${JAVA_ADAPTER_MANIFEST_HEADER}: 1`, `${JAVA_ADAPTER_TYPES_MANIFEST_HEADER}: dm`],
      spiResource: JAVA_ADAPTER_SPI_RESOURCE,
      providers: ["com.example.适配器Provider"],
    });
    const unicodePack = readMarketPackage(createMarketPackage(new Map([["unicode.jar", unicodeJar]]), {
      id: "example:data-adapter:dm",
      kind: "data-adapter",
      version: "1.0.0",
      platformRange: "^5.0.0",
      title: "Unicode Adapter",
      description: "Adapter with valid Unicode Java class identifier",
      provides: ["dm"],
      inputs: [],
      maintainer,
    }, "public"));
    expect(inspectJavaPluginPackage(unicodePack).providerClasses).toEqual(["com.example.适配器Provider"]);
    expect(inspectJavaPluginPackage(unicodePack).declaredAdapterTypes).toEqual(["dm"]);

    // P1-1: Reject data-adapter with empty provides or mismatched OntoPlato-Adapter-Types header
    const emptyProvidesPack = readMarketPackage(createMarketPackage(new Map([["unicode.jar", unicodeJar]]), {
      id: "example:data-adapter:dm",
      kind: "data-adapter",
      version: "1.0.0",
      platformRange: "^5.0.0",
      title: "Empty Provides",
      description: "Missing provides",
      provides: [],
      inputs: [],
      maintainer,
    }, "public"));
    expect(() => inspectJavaPluginPackage(emptyProvidesPack)).toThrow(/must declare at least one adapter type/);

    const mismatchedHeaderPack = readMarketPackage(createMarketPackage(new Map([["unicode.jar", unicodeJar]]), {
      id: "example:data-adapter:oracle",
      kind: "data-adapter",
      version: "1.0.0",
      platformRange: "^5.0.0",
      title: "Mismatch",
      description: "Mismatched header",
      provides: ["oracle"],
      inputs: [],
      maintainer,
    }, "public"));
    expect(() => inspectJavaPluginPackage(mismatchedHeaderPack)).toThrow(/OntoPlato-Adapter-Types/);

    // P1-8: Multi-JAR data-adapter where an earlier JAR has incompatible API v2 and a later JAR has API v1
    // MUST NOT let the later JAR overwrite apiCompatible to true when checkApiCompatibility is false!
    const badFirstJar = buildJar({
      manifestLines: [`${JAVA_ADAPTER_MANIFEST_HEADER}: 2`, "Implementation-Version: 2.0.0"],
      spiResource: JAVA_ADAPTER_SPI_RESOURCE,
      providers: ["com.example.multi.LegacyProvider"],
    });
    const goodSecondJar = buildJar({
      manifestLines: [`${JAVA_ADAPTER_MANIFEST_HEADER}: 1`, "Implementation-Version: 1.0.0"],
      spiResource: JAVA_ADAPTER_SPI_RESOURCE,
      providers: ["com.example.multi.CurrentProvider"],
    });
    const multiJarPack = readMarketPackage(createMarketPackage(new Map([
      ["a-legacy.jar", badFirstJar],
      ["b-current.jar", goodSecondJar],
    ]), {
      id: "example:data-adapter:mixed",
      kind: "data-adapter",
      version: "1.0.0",
      platformRange: "^5.0.0",
      title: "Mixed Multi-JAR",
      description: "Multi-JAR with one incompatible JAR",
      provides: ["mixed-a", "mixed-b"],
      inputs: [],
      maintainer,
    }, "public"));
    const inspectedMulti = inspectJavaPluginPackage(multiJarPack, { checkApiCompatibility: false });
    expect(inspectedMulti.apiCompatible).toBe(false);
    expect(inspectedMulti.jarName).toBe("a-legacy.jar");
    expect(inspectedMulti.declaredApiVersion).toBe("2");
    expect(inspectedMulti.pluginJars).toHaveLength(2);
    expect(inspectedMulti.pluginJars[0]).toMatchObject({ jarName: "a-legacy.jar", apiCompatible: false });
    expect(inspectedMulti.pluginJars[1]).toMatchObject({ jarName: "b-current.jar", apiCompatible: true });

    const ldap = buildIdentityPluginMarketZip({
      exampleYaml: 'plugins:\n  - id: standard-ldap\n    settings:\n      bindPassword: "${LDAP_BIND_PASSWORD}"\n',
    });
    const inspectedLdap = inspectJavaPluginPackage(ldap.pack);
    expect(inspectedLdap).toMatchObject({
      kind: "identity-plugin",
      pluginId: "standard-ldap",
      jarName: "standard-ldap.jar",
      declaredApiVersion: "1",
      expectedApiVersion: 1,
      apiCompatible: true,
      providerClasses: ["com.example.ldap.StandardLdapPlugin"],
      exampleEnvVars: ["LDAP_BIND_PASSWORD"],
    });

    const dm = buildDataAdapterMarketZip();
    const inspectedDm = inspectJavaPluginPackage(dm.pack);
    expect(inspectedDm).toMatchObject({
      kind: "data-adapter",
      pluginId: "dm",
      jarName: "dm-adapter.jar",
      declaredApiVersion: "1",
      expectedApiVersion: 1,
      apiCompatible: true,
      providerClasses: ["com.example.dm.DmAdapterProvider"],
      jarFiles: ["dm-adapter.jar", "dm-jdbc-driver.jar"],
    });

    // Reject incompatible SPI API version
    const v2Ldap = buildIdentityPluginMarketZip({ apiVersion: "2" });
    expect(() => inspectJavaPluginPackage(v2Ldap.pack)).toThrow(/Incompatible identity API version.*declares 2.*expected 1/);

    // Reject multiple SPI providers in an identity plugin
    const multiProviderJar = buildJar({
      manifestLines: [`${JAVA_IDENTITY_MANIFEST_HEADER}: 1`],
      spiResource: JAVA_IDENTITY_SPI_RESOURCE,
      providers: ["com.example.One", "com.example.Two"],
    });
    const multiPack = readMarketPackage(createMarketPackage(new Map([["multi.jar", multiProviderJar]]), {
      id: "example:identity-plugin:multi-id",
      kind: "identity-plugin",
      version: "1.0.0",
      platformRange: "^5.0.0",
      title: "Multi",
      description: "Invalid multi provider",
      provides: ["password"],
      inputs: [],
      maintainer,
    }, "public"));
    expect(() => inspectJavaPluginPackage(multiPack)).toThrow(/exactly one SPI provider/);

    // Reject missing provider class inside JAR
    const missingClassJar = buildJar({
      manifestLines: [`${JAVA_ADAPTER_MANIFEST_HEADER}: 1`],
      spiResource: JAVA_ADAPTER_SPI_RESOURCE,
      providers: ["com.example.MissingProvider"],
      classNames: [],
    });
    const missingClassPack = readMarketPackage(createMarketPackage(new Map([["missing.jar", missingClassJar]]), {
      id: "example:data-adapter:missing",
      kind: "data-adapter",
      version: "1.0.0",
      platformRange: "^5.0.0",
      title: "Missing",
      description: "Missing class",
      provides: ["missing"],
      inputs: [],
      maintainer,
    }, "public"));
    expect(() => inspectJavaPluginPackage(missingClassPack)).toThrow(/Declared SPI provider class/);

    // Reject corrupt JAR bytes
    const corruptPack = readMarketPackage(createMarketPackage(new Map([["broken.jar", Buffer.from("not-a-zip")]]), {
      id: "example:data-adapter:broken",
      kind: "data-adapter",
      version: "1.0.0",
      platformRange: "^5.0.0",
      title: "Broken",
      description: "Corrupt JAR",
      provides: ["broken"],
      inputs: [],
      maintainer,
    }, "public"));
    expect(() => inspectJavaPluginPackage(corruptPack)).toThrow(/Unreadable JAR archive/);

    // Reject invalid identity plugin ID (dots/underscores forbidden by IdentityPluginConfig.ID_PATTERN)
    const badIdJar = buildJar({
      manifestLines: [`${JAVA_IDENTITY_MANIFEST_HEADER}: 1`],
      spiResource: JAVA_IDENTITY_SPI_RESOURCE,
      providers: ["com.example.BadIdPlugin"],
    });
    const badIdPack = readMarketPackage(createMarketPackage(new Map([["bad.jar", badIdJar]]), {
      id: "example:identity-plugin:bad_id",
      kind: "identity-plugin",
      version: "1.0.0",
      platformRange: "^5.0.0",
      title: "Bad ID",
      description: "Invalid native ID",
      provides: ["password"],
      inputs: [],
      maintainer,
    }, "public"));
    expect(() => inspectJavaPluginPackage(badIdPack)).toThrow(/Identity plugin package name/);
  });

  it("stages identity-plugin and data-adapter packages via stageMarketSource (payload/ and wrapped payload.zip) and rejects invalid SPI", async () => {
    const root = await makeTempDir();
    const emptyPublic: MarketIndex = { source: "public", entries: [] };

    // 1. Identity plugin submitted as payload/ directory
    const ldapDir = join(root, "identity-plugins", "standard-ldap-1.0.0");
    const ldapPayloadDir = join(ldapDir, "payload");
    await mkdir(ldapPayloadDir, { recursive: true });
    const ldap = buildIdentityPluginMarketZip();
    await writeFile(join(ldapDir, "market.json"), JSON.stringify({
      id: "example:identity-plugin:standard-ldap",
      kind: "identity-plugin",
      version: "1.0.0",
      platformRange: "^5.0.0",
      title: "Standard LDAP",
      description: "Enterprise LDAP authentication",
      provides: ["password"],
      inputs: [],
      maintainer,
    }, null, 2));
    await writeFile(join(ldapPayloadDir, "standard-ldap.jar"), ldap.jar);

    // 2. Data adapter submitted as wrapped payload.zip (dm/dm-adapter.jar + dm/dm-jdbc-driver.jar)
    const dmDir = join(root, "data-adapters", "dm-1.0.0");
    await mkdir(dmDir, { recursive: true });
    const dm = buildDataAdapterMarketZip();
    const wrappedZip = new AdmZip();
    wrappedZip.addFile("dm/dm-adapter.jar", dm.jar);
    wrappedZip.addFile("dm/dm-jdbc-driver.jar", dm.driverJar);
    await writeFile(join(dmDir, "market.json"), JSON.stringify({
      id: "example:data-adapter:dm",
      kind: "data-adapter",
      version: "1.0.0",
      platformRange: "^5.0.0",
      title: "Dameng Adapter",
      description: "External Dameng JDBC adapter",
      provides: ["dm"],
      inputs: [],
      maintainer,
    }, null, 2));
    await writeFile(join(dmDir, "payload.zip"), wrappedZip.toBuffer());

    const staged = await stageMarketSource({
      source: "public",
      packagesDir: root,
      previous: emptyPublic,
      changes: { maintainers: [], archive: [] },
      platformVersion: "5.1.0-dev",
    });
    expect(staged.hasChanges).toBe(true);
    expect(staged.artifacts).toHaveLength(2);
    expect(staged.index.entries.map(e => e.id).sort()).toEqual([
      "example:data-adapter:dm",
      "example:identity-plugin:standard-ldap",
    ]);

    // Staged wrapped data-adapter artifact must place ontoplato-market.json inside dm/ and verify cleanly
    const dmArtifact = staged.artifacts.find(a => a.id === "example:data-adapter:dm")!;
    const parsedDm = readMarketPackage(dmArtifact.bytes);
    expect(inspectJavaPluginPackage(parsedDm).providerClasses).toEqual(["com.example.dm.DmAdapterProvider"]);

    // Incompatible SPI v2 must be rejected by stageMarketSource
    const badRoot = await makeTempDir();
    const badDir = join(badRoot, "bad-adapter");
    const badPayload = join(badDir, "payload");
    await mkdir(badPayload, { recursive: true });
    const badDm = buildDataAdapterMarketZip({ pluginDir: "oracle", apiVersion: "2" });
    await writeFile(join(badDir, "market.json"), JSON.stringify({
      id: "example:data-adapter:oracle",
      kind: "data-adapter",
      version: "2.0.0",
      platformRange: "^5.0.0",
      title: "Oracle v2",
      description: "Incompatible SPI v2",
      provides: ["oracle"],
      inputs: [],
      maintainer,
    }, null, 2));
    await writeFile(join(badPayload, "oracle-adapter.jar"), badDm.jar);
    await expect(stageMarketSource({
      source: "public",
      packagesDir: badRoot,
      previous: emptyPublic,
      changes: { maintainers: [], archive: [] },
      platformVersion: "5.1.0-dev",
    })).rejects.toThrow(/Incompatible adapter API version/);
  });

  it("enforces deployment-only scope, derives slot+marketId UUIDv5, rejects partial manifests, preserves omitted pendingStatus, and keeps custom slot on upgrade", async () => {
    const ldap = buildIdentityPluginMarketZip();
    const dm = buildDataAdapterMarketZip();

    // P1-1: UUIDv5 includes kind, directory slot, and full marketId
    const ldapUuid = diskPluginInstanceId("identity-plugin", "standard-ldap", "example:identity-plugin:standard-ldap");
    expect(z.string().uuid().parse(ldapUuid)).toBe(ldapUuid);
    expect(ldapUuid).not.toBe(diskPluginInstanceId("identity-plugin", "standard-ldap", "other:identity-plugin:standard-ldap"));
    expect(diskPluginInstanceId("identity-plugin", "dm", "example:identity-plugin:dm"))
      .not.toBe(diskPluginInstanceId("data-adapter", "dm", "example:data-adapter:dm"));

    await expect(identityPluginMarketOwner.preflight({
      actor: { ...deploymentActor, scope: { kind: "domain", domainId: "domain-a" } },
      package: ldap.pack,
      choices: {},
      available: [ldap.pack.manifest],
    })).rejects.toMatchObject({ status: 422, code: "MARKET_SCOPE_UNSUPPORTED" });

    await expect(dataAdapterMarketOwner.preflight({
      actor: { ...deploymentActor, scope: { kind: "domain", domainId: "domain-a" } },
      package: dm.pack,
      choices: {},
      available: [dm.pack.manifest],
    })).rejects.toMatchObject({ status: 422, code: "MARKET_SCOPE_UNSUPPORTED" });

    // P1-3: omitted pendingStatus (from Jackson NON_NULL) parses as null without failing the whole snapshot
    mocks.postStorage.mockImplementation(async (_op: string, endpoint: string) => {
      if (endpoint === JAVA_IDENTITY_PLUGIN_MARKET_PATHS.runtime) {
        return {
          expectedApiVersion: 1,
          plugins: [
            {
              kind: "identity-plugin",
              pluginId: "standard-ldap",
              runtimeStatus: "loaded",
              declaredApiVersion: "1",
              expectedApiVersion: 1,
              pendingStatus: "active",
              diskPresent: true,
              diskMarketId: ldap.pack.manifest.id,
              diskTitle: "Standard LDAP",
              diskVersion: "1.0.0",
              diskPlatformRange: "^5.0.0",
              diskSourceLevel: "public",
              diskChecksum: ldap.pack.manifest.checksum,
              diskDeclaredApiVersion: "1",
              restartRequired: false,
            },
            {
              kind: "identity-plugin",
              pluginId: "broken-link",
              runtimeStatus: "unavailable",
              expectedApiVersion: 1,
              failureReason: "Symbolic link is not allowed as a plugin directory",
              diskPresent: true,
              restartRequired: false,
            },
          ],
        };
      }
      if (endpoint === JAVA_DATA_ADAPTER_MARKET_PATHS.runtime) {
        return { expectedApiVersion: 1, builtInTypes: ["multi", "postgresql"], plugins: [] };
      }
      throw new Error(`Unexpected postStorage call: ${endpoint}`);
    });
    const snapshot = await readJavaPluginDiskAndRuntime(superCredentials);
    expect(snapshot.pluginRuntime.readable).toBe(true);
    expect(snapshot.pluginRuntime.plugins).toEqual(expect.arrayContaining([
      expect.objectContaining({ pluginId: "broken-link", runtimeStatus: "unavailable", pendingStatus: null }),
    ]));
    expect(snapshot.installations).toEqual([
      expect.objectContaining({
        instanceId: ldapUuid,
        id: ldap.pack.manifest.id,
        title: "Standard LDAP",
        version: "1.0.0",
        platformRange: "^5.0.0",
        sourceLevel: "public",
        products: [{ kind: "identity-plugin", id: "standard-ldap", version: "1.0.0", ownership: "installed" }],
      }),
    ]);
    // Disk-synthesized Java plugin installations must not fabricate acquisition: "source".
    expect(snapshot.installations[0]?.acquisition).toBeUndefined();
    expect(Object.hasOwn(snapshot.installations[0]!, "acquisition")).toBe(false);

    // P1-4: partial or invalid-SemVer manifests (missing fields, garbled platformRange, non-canonical version) are NEVER synthesized
    expect(synthesizeDiskPluginInstallation({
      kind: "data-adapter", pluginId: "partial", runtimeStatus: "loaded", expectedApiVersion: 1,
      pendingStatus: "active", diskPresent: true, diskMarketId: "example:data-adapter:partial",
      diskVersion: "1.0.0", diskChecksum: dm.pack.manifest.checksum, diskSourceLevel: "public",
      restartRequired: false,
    })).toBeUndefined();
    expect(synthesizeDiskPluginInstallation({
      kind: "data-adapter", pluginId: "garbled", runtimeStatus: "loaded", expectedApiVersion: 1,
      pendingStatus: "active", diskPresent: true, diskMarketId: "example:data-adapter:garbled",
      diskVersion: "1.0.0", diskPlatformRange: "garbled", diskChecksum: dm.pack.manifest.checksum,
      diskSourceLevel: "public", restartRequired: false,
    })).toBeUndefined();
    expect(synthesizeDiskPluginInstallation({
      kind: "data-adapter", pluginId: "badver", runtimeStatus: "loaded", expectedApiVersion: 1,
      pendingStatus: "active", diskPresent: true, diskMarketId: "example:data-adapter:badver",
      diskVersion: "v1.0.0", diskPlatformRange: "^5.0.0", diskChecksum: dm.pack.manifest.checksum,
      diskSourceLevel: "public", restartRequired: false,
    })).toBeUndefined();
    expect(synthesizeDiskPluginInstallation({
      kind: "data-adapter", pluginId: "manual", runtimeStatus: "loaded", expectedApiVersion: 1,
      pendingStatus: "active", diskPresent: true, restartRequired: false,
    })).toBeUndefined();

    // P1-2: upgrading a plugin installed in a custom directory slot preserves that actual slot on preflight and save
    const dmV2 = buildDataAdapterMarketZip({ pluginDir: "dm", version: "2.0.0", provides: ["dm"] });
    const customPrevious: MarketInstallation = {
      instanceId: diskPluginInstanceId("data-adapter", "dm-custom", "example:data-adapter:dm"),
      id: "example:data-adapter:dm",
      title: "Dameng Data Adapter",
      version: "1.0.0",
      platformRange: "^5.0.0",
      checksum: dm.pack.manifest.checksum,
      sourceLevel: "public",
      acquisition: "source",
      scope: { kind: "deployment" },
      inputs: {},
      products: [{ kind: "data-adapter", id: "dm-custom", version: "1.0.0", ownership: "installed" }],
      grants: [],
    };
    const seenSlots: string[] = [];
    mocks.postStorage.mockImplementation(async (_op: string, endpoint: string, body: unknown) => {
      const form = body as FormData;
      const meta = JSON.parse(await (form.get("metadata") as Blob).text()) as { pluginDir: string; replacing: boolean };
      seenSlots.push(meta.pluginDir);
      expect(meta.replacing).toBe(true);
      if (endpoint === JAVA_DATA_ADAPTER_MARKET_PATHS.preflight) {
        return { pluginDir: meta.pluginDir, expectedApiVersion: 1, providerTypes: ["dm"], issues: [], impacts: [] };
      }
      if (endpoint === JAVA_DATA_ADAPTER_MARKET_PATHS.save) {
        return { providerTypes: ["dm"], restartRequired: true };
      }
      throw new Error(`Unexpected postStorage call: ${endpoint}`);
    });
    const upgradePreflight = await dataAdapterMarketOwner.preflight({
      actor: deploymentActor, package: dmV2.pack, previous: customPrevious, choices: {}, available: [dmV2.pack.manifest],
    });
    const upgradeResult = await dataAdapterMarketOwner.installOrReplace({
      actor: deploymentActor, package: dmV2.pack, previous: customPrevious, choices: {},
      available: [dmV2.pack.manifest], prepared: upgradePreflight.prepared,
      installation: { ...customPrevious, version: "2.0.0", checksum: dmV2.pack.manifest.checksum },
      dependencies: new Map(),
    });
    expect(seenSlots).toEqual(["dm-custom", "dm-custom"]);
    expect(upgradeResult.products).toEqual([
      { kind: "data-adapter", id: "dm-custom", version: "2.0.0", ownership: "installed" },
    ]);

    mocks.postStorage.mockRejectedValue(new HttpError(503, "data-engine unavailable", "BACKEND_UNAVAILABLE"));
    const unavailable = await readJavaPluginDiskAndRuntime(superCredentials);
    expect(unavailable.pluginRuntime.readable).toBe(false);
    expect(unavailable.pluginRuntime.plugins).toEqual([]);
  });

  it("rejects Java plugins whose expanded multipart payload exceeds the 256 MiB data-engine limit during preflight", async () => {
    expect(JAVA_PLUGIN_MAX_PACKAGE_BYTES).toBe(256 * 1024 * 1024);
    const ldap = buildIdentityPluginMarketZip();
    const dm = buildDataAdapterMarketZip();
    mocks.postStorage.mockReset();

    setJavaPluginMaxPackageBytesForTest(128);
    try {
      await expect(identityPluginMarketOwner.preflight({
        actor: deploymentActor,
        package: ldap.pack,
        choices: {},
        available: [ldap.pack.manifest],
      })).rejects.toMatchObject({
        status: 413,
        code: "UPLOAD_TOO_LARGE",
        details: { maxBytes: 128 },
      });

      await expect(dataAdapterMarketOwner.preflight({
        actor: { ...deploymentActor, credentials: { ...superCredentials, locale: "zh-CN" } },
        package: dm.pack,
        choices: {},
        available: [dm.pack.manifest],
      })).rejects.toMatchObject({
        status: 413,
        code: "UPLOAD_TOO_LARGE",
        message: expect.stringContaining("data-engine"),
        details: { maxBytes: 128 },
      });

      expect(mocks.postStorage).not.toHaveBeenCalled();
    } finally {
      setJavaPluginMaxPackageBytesForTest();
    }
  });

  it("evaluates identity-plugin and data-adapter disk SPI, offline candidates, and unreadable states in platform upgrade preflight", async () => {
    const ldapV1 = buildIdentityPluginMarketZip({ version: "1.0.0", platformRange: ">=5.0.0 <7.0.0" });
    const dmV1 = buildDataAdapterMarketZip({ version: "1.0.0", platformRange: ">=5.0.0 <7.0.0" });
    const badSpiId = "example:identity-plugin:legacy-cas";
    const ldapInstanceId = diskPluginInstanceId("identity-plugin", "standard-ldap", ldapV1.pack.manifest.id);
    const dmInstanceId = diskPluginInstanceId("data-adapter", "dm", dmV1.pack.manifest.id);
    const badSpiInstanceId = diskPluginInstanceId("identity-plugin", "legacy-cas", badSpiId);
    const diskInstallations: MarketInstallation[] = [
      {
        instanceId: ldapInstanceId,
        id: ldapV1.pack.manifest.id,
        title: "Standard LDAP",
        version: "1.0.0",
        platformRange: ">=5.0.0 <7.0.0",
        checksum: ldapV1.pack.manifest.checksum,
        sourceLevel: "public",
        acquisition: "source",
        scope: { kind: "deployment" },
        inputs: {},
        products: [{ kind: "identity-plugin", id: "standard-ldap", version: "1.0.0", ownership: "installed" }],
        grants: [],
      },
      {
        instanceId: dmInstanceId,
        id: dmV1.pack.manifest.id,
        title: "Dameng Adapter",
        version: "1.0.0",
        platformRange: ">=5.0.0 <7.0.0",
        checksum: dmV1.pack.manifest.checksum,
        sourceLevel: "public",
        acquisition: "source",
        scope: { kind: "deployment" },
        inputs: {},
        products: [{ kind: "data-adapter", id: "dm", version: "1.0.0", ownership: "installed" }],
        grants: [],
      },
      {
        instanceId: badSpiInstanceId,
        id: badSpiId,
        title: "Legacy CAS",
        version: "1.0.0",
        platformRange: ">=5.0.0 <7.0.0",
        checksum: `sha256:${"b".repeat(64)}`,
        sourceLevel: "public",
        acquisition: "source",
        scope: { kind: "deployment" },
        inputs: {},
        products: [{ kind: "identity-plugin", id: "legacy-cas", version: "1.0.0", ownership: "installed" }],
        grants: [],
      },
    ];

    const emptyDbInventory = async () => ({
      scope: { kind: "deployment" as const },
      installations: [],
    });

    // 1. Target SPI provided: matching SPI => compatible, mismatched SPI => platform_incompatible
    const withTargetSpi = await runPlatformUpgradePreflight(
      superCredentials,
      {
        targetRelease: "v5.1.0",
        targetVersion: "5.1.0",
        targetBuiltins: { builtins: [], targetPluginSpi: { identityApiVersion: 1, adapterApiVersion: 1 } },
      },
      [],
      {
        currentVersion: () => "5.1.0",
        readInventory: emptyDbInventory,
        readDiskPlugins: async () => ({
          installations: diskInstallations,
          pluginRuntime: {
            readable: true,
            plugins: [
              {
                kind: "identity-plugin", pluginId: "standard-ldap", instanceId: ldapInstanceId,
                runtimeStatus: "loaded", declaredApiVersion: "1", diskDeclaredApiVersion: "1", expectedApiVersion: 1,
                pendingStatus: "active", diskPresent: true, restartRequired: false, restartService: "data-engine",
              },
              {
                kind: "data-adapter", pluginId: "dm", instanceId: dmInstanceId,
                runtimeStatus: "loaded", declaredApiVersion: "1", diskDeclaredApiVersion: "1", expectedApiVersion: 1,
                pendingStatus: "active", diskPresent: true, restartRequired: false, restartService: "data-engine",
              },
              {
                kind: "identity-plugin", pluginId: "legacy-cas", instanceId: badSpiInstanceId,
                runtimeStatus: "failed", declaredApiVersion: "2", diskDeclaredApiVersion: "2", expectedApiVersion: 1,
                failureReason: "Incompatible identity API version: plugin declares 2, expected 1",
                pendingStatus: "active", diskPresent: true, restartRequired: false, restartService: "data-engine",
              },
            ],
          },
        }),
        sourceDeps: { env: {} },
      },
    );
    expect(marketPlatformUpgradePreflightResponseSchema.parse(withTargetSpi)).toEqual(withTargetSpi);
    const byId = new Map(withTargetSpi.rows.map(row => [row.id, row]));
    expect(byId.get(ldapV1.pack.manifest.id)).toMatchObject({ verdict: "compatible", unconfirmedFacts: [] });
    expect(byId.get(dmV1.pack.manifest.id)).toMatchObject({ verdict: "compatible", unconfirmedFacts: [] });
    expect(byId.get(badSpiId)).toMatchObject({ verdict: "platform_incompatible" });

    // 2. P1-5: v1 (API 1) running in JVM, v2 (API 2) staged on disk -> preflight checks diskDeclaredApiVersion ("2"), not running ("1")
    const pendingDiskSpiMismatch = await runPlatformUpgradePreflight(
      superCredentials,
      {
        targetRelease: "v5.2.0",
        targetVersion: "5.2.0",
        targetBuiltins: { builtins: [], targetPluginSpi: { identityApiVersion: 1 } },
      },
      [],
      {
        currentVersion: () => "5.1.0",
        readInventory: emptyDbInventory,
        readDiskPlugins: async () => ({
          installations: [diskInstallations[0]!],
          pluginRuntime: {
            readable: true,
            plugins: [{
              kind: "identity-plugin", pluginId: "standard-ldap", instanceId: ldapInstanceId,
              runtimeStatus: "loaded", declaredApiVersion: "1", diskDeclaredApiVersion: "2", expectedApiVersion: 1,
              pendingStatus: "pending_replace", diskPresent: true, restartRequired: true, restartService: "data-engine",
            }],
          },
        }),
        sourceDeps: { env: {} },
      },
    );
    expect(pendingDiskSpiMismatch.rows[0]).toMatchObject({ verdict: "platform_incompatible" });

    // 2b. P1-5: disk replaced with JAR missing API version header -> MUST NOT fall back to running startup SPI ("1");
    // reports candidate_unconfirmed with ["owner_spi"].
    const diskMissingHeader = await runPlatformUpgradePreflight(
      superCredentials,
      {
        targetRelease: "v5.2.0",
        targetVersion: "5.2.0",
        targetBuiltins: { builtins: [], targetPluginSpi: { identityApiVersion: 1 } },
      },
      [],
      {
        currentVersion: () => "5.1.0",
        readInventory: emptyDbInventory,
        readDiskPlugins: async () => ({
          installations: [diskInstallations[0]!],
          pluginRuntime: {
            readable: true,
            plugins: [{
              kind: "identity-plugin", pluginId: "standard-ldap", instanceId: ldapInstanceId,
              runtimeStatus: "loaded", declaredApiVersion: "1",
              diskDeclaredApiVersions: [], diskMissingApiVersionHeader: true,
              expectedApiVersion: 1, pendingStatus: "pending_replace", diskPresent: true,
              restartRequired: true, restartService: "data-engine",
            }],
          },
        }),
        sourceDeps: { env: {} },
      },
    );
    expect(diskMissingHeader.rows[0]).toMatchObject({
      verdict: "candidate_unconfirmed",
      unconfirmedFacts: ["owner_spi"],
    });

    // 2c. P1-5: multi-JAR on disk declaring ["2", "1"] against target SPI 2 -> MUST report platform_incompatible
    // even though the first JAR matches target 2!
    const multiJarMixedSpi = await runPlatformUpgradePreflight(
      superCredentials,
      {
        targetRelease: "v6.0.0",
        targetVersion: "6.0.0",
        targetBuiltins: { builtins: [], targetPluginSpi: { adapterApiVersion: 2 } },
      },
      [],
      {
        currentVersion: () => "5.1.0",
        readInventory: emptyDbInventory,
        readDiskPlugins: async () => ({
          installations: [diskInstallations[1]!],
          pluginRuntime: {
            readable: true,
            plugins: [{
              kind: "data-adapter", pluginId: "dm", instanceId: dmInstanceId,
              runtimeStatus: "loaded", declaredApiVersion: "1",
              diskDeclaredApiVersion: "2", diskDeclaredApiVersions: ["2", "1"],
              expectedApiVersion: 1, pendingStatus: "pending_replace", diskPresent: true,
              restartRequired: true, restartService: "data-engine",
            }],
          },
        }),
        sourceDeps: { env: {} },
      },
    );
    expect(multiJarMixedSpi.rows[0]).toMatchObject({ verdict: "platform_incompatible" });
    expect(multiJarMixedSpi.rows[0]!.reason).toContain("1");
    expect(multiJarMixedSpi.rows[0]!.reason).toContain("2");

    // 3. Missing targetPluginSpi => candidate_unconfirmed with ["owner_spi"]
    const missingSpi = await runPlatformUpgradePreflight(
      superCredentials,
      { targetRelease: "v6.0.0", targetVersion: "6.0.0", targetBuiltins: { builtins: [] } },
      [],
      {
        currentVersion: () => "5.1.0",
        readInventory: emptyDbInventory,
        readDiskPlugins: async () => ({
          installations: [diskInstallations[0]!],
          pluginRuntime: {
            readable: true,
            plugins: [{
              kind: "identity-plugin", pluginId: "standard-ldap", instanceId: ldapInstanceId,
              runtimeStatus: "loaded", declaredApiVersion: "1", diskDeclaredApiVersion: "1", expectedApiVersion: 1,
              pendingStatus: "active", diskPresent: true, restartRequired: false, restartService: "data-engine",
            }],
          },
        }),
        sourceDeps: { env: {} },
      },
    );
    expect(missingSpi.rows[0]).toMatchObject({ verdict: "candidate_unconfirmed", unconfirmedFacts: ["owner_spi"] });

    // 4. P1-3: Unreadable runtime in deployment scope MUST fail with 503 instead of silently returning 0 rows
    await expect(runPlatformUpgradePreflight(
      superCredentials,
      {
        targetRelease: "v5.1.0",
        targetVersion: "5.1.0",
        targetBuiltins: { builtins: [] },
        targetPluginSpi: { identityApiVersion: 1 },
      },
      [],
      {
        currentVersion: () => "5.1.0",
        readInventory: emptyDbInventory,
        readDiskPlugins: async () => ({
          installations: [],
          pluginRuntime: { readable: false, error: "data-engine unreachable", plugins: [] },
        }),
        sourceDeps: { env: {} },
      },
    )).rejects.toMatchObject({ status: 503, code: "MARKET_PLUGIN_RUNTIME_UNAVAILABLE" });

    // 5. P1-3: Single unreadable symlink directory without marketId MUST also fail honestly (never swallowed)
    await expect(runPlatformUpgradePreflight(
      superCredentials,
      {
        targetRelease: "v5.1.0",
        targetVersion: "5.1.0",
        targetBuiltins: { builtins: [] },
        targetPluginSpi: { identityApiVersion: 1 },
      },
      [],
      {
        currentVersion: () => "5.1.0",
        readInventory: emptyDbInventory,
        readDiskPlugins: async () => ({
          installations: [],
          pluginRuntime: {
            readable: true,
            plugins: [{
              kind: "identity-plugin", pluginId: "symlink-evil", runtimeStatus: "unavailable",
              failureReason: "Symbolic link is not allowed as a plugin directory",
              pendingStatus: null, diskPresent: true, restartRequired: false, restartService: "data-engine",
            }],
          },
        }),
        sourceDeps: { env: {} },
      },
    )).rejects.toMatchObject({ status: 503, code: "MARKET_PLUGIN_RUNTIME_UNAVAILABLE" });

    // 6. P1-6: Offline --package Java candidates must verify SPI against targetPluginSpi before marking artifact_checked
    const ldapV2BadSpi = buildIdentityPluginMarketZip({ version: "2.0.0", apiVersion: "1", platformRange: "^6.0.0" });
    const ldapV2GoodSpi = buildIdentityPluginMarketZip({ version: "2.1.0", apiVersion: "2", platformRange: "^6.0.0" });
    const targetSpiBump = await runPlatformUpgradePreflight(
      superCredentials,
      {
        targetRelease: "v6.0.0",
        targetVersion: "6.0.0",
        targetBuiltins: { builtins: [], targetPluginSpi: { identityApiVersion: 1 } },
        targetPluginSpi: { identityApiVersion: 2 },
      },
      [ldapV2BadSpi.bytes, ldapV2GoodSpi.bytes],
      {
        currentVersion: () => "5.1.0",
        readInventory: emptyDbInventory,
        readDiskPlugins: async () => ({
          installations: [diskInstallations[0]!],
          pluginRuntime: {
            readable: true,
            plugins: [{
              kind: "identity-plugin", pluginId: "standard-ldap", instanceId: ldapInstanceId,
              runtimeStatus: "loaded", declaredApiVersion: "1", diskDeclaredApiVersion: "1", expectedApiVersion: 1,
              pendingStatus: "active", diskPresent: true, restartRequired: false, restartService: "data-engine",
            }],
          },
        }),
        sourceDeps: { env: {} },
      },
    );
    expect(targetSpiBump.rows[0]).toMatchObject({ verdict: "platform_incompatible" });
    expect(targetSpiBump.rows[0]!.candidates).toEqual([
      expect.objectContaining({
        source: "file",
        version: "2.1.0",
        matchLevel: "artifact_checked",
        ownerConfirmed: true,
        unconfirmedFacts: [],
      }),
    ]);
  });

  it("localizes Java data-adapter and identity-plugin blocker messages and resolutions in zh-CN and en", async () => {
    const zhActor = {
      userId: "superAdmin",
      credentials: { token: "super-token", locale: "zh-CN" },
      scope: { kind: "deployment" as const },
    };
    const dmInstallation: MarketInstallation = {
      instanceId: "55555555-5555-4555-8555-555555555555",
      id: "example:data-adapter:dm",
      title: "Dameng Data Adapter",
      version: "1.0.0",
      platformRange: "^5.0.0",
      checksum: `sha256:${"a".repeat(64)}`,
      sourceLevel: "public",
      acquisition: "file",
      scope: { kind: "deployment" },
      inputs: {},
      products: [
        { kind: "DATA_ADAPTER", id: "dm", version: "1.0.0", ownership: "installed" },
        { kind: "DATA_ADAPTER_TYPE", id: "dm", version: "1.0.0", ownership: "installed" },
      ],
      grants: [],
    };
    const ldapInstallation: MarketInstallation = {
      instanceId: "66666666-6666-4666-8666-666666666666",
      id: "example:identity-plugin:standard-ldap",
      title: "Standard LDAP",
      version: "1.0.0",
      platformRange: "^5.0.0",
      checksum: `sha256:${"b".repeat(64)}`,
      sourceLevel: "public",
      acquisition: "file",
      scope: { kind: "deployment" },
      inputs: {},
      products: [{ kind: "IDENTITY_PLUGIN", id: "standard-ldap", version: "1.0.0", ownership: "installed" }],
      grants: [],
    };

    // 1. Data-adapter uninstall preflight (single and multi with structured params)
    mocks.postStorage.mockResolvedValueOnce({
      pluginDir: "dm",
      providerTypes: ["dm"],
      issues: [
        {
          code: "DATA_ADAPTER_IN_USE",
          message: "Domain 'domain-sales' uses adapter type 'dm' as its active data source.",
          reference: "domain-sales/single",
          resolution: "Delete, migrate, or reconfigure the data source in domain 'domain-sales' under Domain Settings -> Data Sources before uninstalling adapter type 'dm'.",
          params: { mode: "single", domainId: "domain-sales", adapterType: "dm", operation: "uninstall" },
        },
        {
          code: "DATA_ADAPTER_IN_USE",
          message: "Domain 'domain-ops' multi-source data source 'erp' (ERP Primary) uses adapter type 'dm'.",
          reference: "domain-ops/multi/erp",
          resolution: "Delete, migrate, or reconfigure data source 'erp' in domain 'domain-ops' under Domain Settings -> Data Sources before uninstalling adapter type 'dm'.",
          params: { mode: "multi", domainId: "domain-ops", sourceId: "erp", sourceLabel: "ERP Primary", adapterType: "dm", operation: "uninstall" },
        },
        {
          code: "CUSTOM_UNKNOWN_CODE",
          message: "Raw Java message for unknown code.",
          reference: "dm",
          resolution: "Raw Java resolution.",
        },
      ],
      impacts: [],
    });
    const zhAdapterPreflight = await dataAdapterMarketOwner.preflightUninstall({
      actor: zhActor,
      installation: dmInstallation,
    });
    expect(zhAdapterPreflight.issues).toHaveLength(3);
    expect(zhAdapterPreflight.issues[0]).toMatchObject({
      code: "DATA_ADAPTER_IN_USE",
      reference: "domain-sales/single",
    });
    expect(zhAdapterPreflight.issues[0]!.message).toContain("域“domain-sales”");
    expect(zhAdapterPreflight.issues[0]!.message).toContain("dm");
    expect(zhAdapterPreflight.issues[0]!.message).not.toContain("uses adapter type");
    expect(zhAdapterPreflight.issues[0]!.resolution).toContain("域设置 → 数据源");
    expect(zhAdapterPreflight.issues[0]!.resolution).toContain("删除、迁移或改配");
    expect(zhAdapterPreflight.issues[0]!.resolution).not.toContain("Delete, migrate");
    expect(zhAdapterPreflight.issues[0]!.resolution).not.toContain("Domain Settings -> Data Sources");

    expect(zhAdapterPreflight.issues[1]!.message).toContain("erp (ERP Primary)");
    expect(zhAdapterPreflight.issues[1]!.message).toContain("多数据源");
    expect(zhAdapterPreflight.issues[1]!.resolution).toContain("数据源“erp”");
    expect(zhAdapterPreflight.issues[1]!.resolution).not.toContain("Delete, migrate");

    // Unknown codes fall back verbatim to Java's text
    expect(zhAdapterPreflight.issues[2]).toEqual({
      code: "CUSTOM_UNKNOWN_CODE",
      message: "Raw Java message for unknown code.",
      reference: "dm",
      resolution: "Raw Java resolution.",
    });

    // English locale emits clean localized English with canonical arrow path
    mocks.postStorage.mockResolvedValueOnce({
      pluginDir: "dm",
      providerTypes: ["dm"],
      issues: [
        {
          code: "DATA_ADAPTER_IN_USE",
          message: "Domain 'domain-sales' uses adapter type 'dm' as its active data source.",
          reference: "domain-sales/single",
          resolution: "Delete, migrate, or reconfigure the data source in domain 'domain-sales' under Domain Settings -> Data Sources before uninstalling adapter type 'dm'.",
          params: { mode: "single", domainId: "domain-sales", adapterType: "dm", operation: "uninstall" },
        },
      ],
      impacts: [],
    });
    const enAdapterPreflight = await dataAdapterMarketOwner.preflightUninstall({
      actor: deploymentActor,
      installation: dmInstallation,
    });
    expect(enAdapterPreflight.issues[0]!.message).toBe(
      "Domain 'domain-sales' uses adapter type 'dm' as its active data source.",
    );
    expect(enAdapterPreflight.issues[0]!.resolution).toContain("Domain Settings → Data Sources");

    // 2. Data-adapter upgrade preflight (removing an in-use type + type conflict)
    const dmV2 = buildDataAdapterMarketZip({ version: "2.0.0", provides: ["dm-v2"] });
    mocks.postStorage.mockResolvedValueOnce({
      pluginDir: "dm",
      expectedApiVersion: 1,
      providerTypes: ["dm-v2"],
      issues: [
        {
          code: "DATA_ADAPTER_IN_USE",
          message: "Domain 'domain-sales' uses adapter type 'dm' as its active data source.",
          reference: "domain-sales/single",
          resolution: "Delete, migrate, or reconfigure...",
          params: { mode: "single", domainId: "domain-sales", adapterType: "dm", operation: "upgrade" },
        },
        {
          code: "DATA_ADAPTER_TYPE_CONFLICT",
          message: "Data adapter type 'postgresql' conflicts with a built-in data adapter.",
          reference: "postgresql",
          params: { adapterType: "postgresql", conflictKind: "builtin" },
        },
      ],
      impacts: [],
    });
    const zhUpgradePreflight = await dataAdapterMarketOwner.preflight({
      actor: zhActor,
      package: dmV2.pack,
      previous: dmInstallation,
      choices: {},
      available: [dmV2.pack.manifest],
    });
    expect(zhUpgradePreflight.issues[0]!.resolution).toContain("升级到移除适配器类型“dm”的版本前");
    expect(zhUpgradePreflight.issues[1]!.message).toContain("内置数据适配器冲突");

    // 3. Commit-time 409 OBJECT_IN_USE from data-engine localizes top-level message and details.issues
    mocks.postStorage.mockRejectedValueOnce(new BackendResponseError(409, JSON.stringify({
      code: "OBJECT_IN_USE",
      message: "Domain 'domain-sales' uses adapter type 'dm' as its active data source.",
      issues: [
        {
          code: "DATA_ADAPTER_IN_USE",
          message: "Domain 'domain-sales' uses adapter type 'dm' as its active data source.",
          reference: "domain-sales/single",
          resolution: "Delete, migrate, or reconfigure the data source in domain 'domain-sales' under Domain Settings -> Data Sources before uninstalling adapter type 'dm'.",
          params: { mode: "single", domainId: "domain-sales", adapterType: "dm", operation: "uninstall" },
        },
      ],
    })));
    await expect(dataAdapterMarketOwner.uninstall({
      actor: zhActor,
      installation: dmInstallation,
    })).rejects.toSatisfy((error: unknown) => {
      expect(error).toBeInstanceOf(HttpError);
      const httpErr = error as HttpError;
      expect(httpErr.status).toBe(409);
      expect(httpErr.code).toBe("OBJECT_IN_USE");
      expect(httpErr.message).toContain("域“domain-sales”");
      expect(httpErr.message).not.toContain("uses adapter type");
      const details = httpErr.details as { issues: Array<{ code: string; message: string; resolution?: string }> };
      expect(details.issues[0]!.message).toContain("域“domain-sales”");
      expect(details.issues[0]!.resolution).toContain("域设置 → 数据源");
      expect(details.issues[0]!.resolution).not.toContain("Delete, migrate");
      return true;
    });

    // 4. Identity-plugin uninstall preflight (password, redirect, directory with cron+domains, enabled)
    mocks.postStorage.mockResolvedValueOnce({
      pluginId: "standard-ldap",
      configuredInYaml: true,
      configuredCapabilities: ["password", "redirect", "directory"],
      issues: [
        {
          code: "IDENTITY_PLUGIN_IN_USE",
          message: "Identity plugin 'standard-ldap' is in use for system password login.",
          reference: "identity-plugins.yaml:password",
          resolution: "Disable password login...",
          params: { pluginId: "standard-ldap", capability: "password", activeInMemory: "true" },
        },
        {
          code: "IDENTITY_PLUGIN_IN_USE",
          message: "Identity plugin 'standard-ldap' is in use for SSO redirect login and callback.",
          reference: "/sso/identity-plugins/standard-ldap/callback",
          resolution: "Disable redirect login...",
          params: {
            pluginId: "standard-ldap",
            capability: "redirect",
            callbackPath: "/sso/identity-plugins/standard-ldap/callback",
            activeInMemory: "true",
          },
        },
        {
          code: "IDENTITY_PLUGIN_IN_USE",
          message: "Identity plugin 'standard-ldap' is in use for directory synchronization.",
          reference: "identity-plugins.yaml:directory",
          resolution: "Disable directory synchronization...",
          params: {
            pluginId: "standard-ldap",
            capability: "directory",
            cron: "0 0 * * * *",
            targetDomains: "domain-a, domain-b",
            activeInMemory: "false",
          },
        },
        {
          code: "IDENTITY_PLUGIN_IN_USE",
          message: "Identity plugin 'standard-ldap' is enabled in identity-plugins.yaml.",
          reference: "identity-plugins.yaml",
          resolution: "Set enabled: false...",
          params: { pluginId: "standard-ldap", capability: "enabled", activeInMemory: "false" },
        },
      ],
      impacts: [],
    });
    const zhIdentityPreflight = await identityPluginMarketOwner.preflightUninstall({
      actor: zhActor,
      installation: ldapInstallation,
    });
    expect(zhIdentityPreflight.issues.map(i => i.message)).toEqual([
      expect.stringContaining("系统密码登录"),
      expect.stringContaining("单点跳转登录与回调（/sso/identity-plugins/standard-ldap/callback）"),
      expect.stringContaining("组织目录同步（cron: 0 0 * * * *, domain-a, domain-b）"),
      expect.stringContaining("处于启用状态"),
    ]);
    for (const issue of zhIdentityPreflight.issues) {
      expect(issue.message).not.toContain("Identity plugin 'standard-ldap'");
      expect(issue.resolution).not.toContain("Disable ");
      expect(issue.resolution).not.toContain("Set enabled: false");
    }

    // 5. Uninstall guidance uses plugin-unload restart hint instead of adapter JDBC driver load copy
    mocks.postStorage.mockResolvedValueOnce({ deleted: true });
    const zhIdentityUninstall = await identityPluginMarketOwner.uninstall({
      actor: zhActor,
      installation: ldapInstallation,
    });
    expect(zhIdentityUninstall.restartRequired).toBe(true);
    expect(zhIdentityUninstall.guidance?.restartHint).toBe(
      marketCatalogMessages["zh-CN"]["panels.market.javaPluginUninstallRestartHint"],
    );
    expect(zhIdentityUninstall.guidance?.restartHint).not.toContain("JDBC");
    expect(zhIdentityUninstall.guidance?.steps).toEqual([
      marketCatalogMessages["zh-CN"]["panels.market.javaPluginUninstallRestartHint"],
    ]);

    mocks.postStorage.mockResolvedValueOnce({ deleted: true });
    const enAdapterUninstall = await dataAdapterMarketOwner.uninstall({
      actor: deploymentActor,
      installation: dmInstallation,
    });
    expect(enAdapterUninstall.restartRequired).toBe(true);
    expect(enAdapterUninstall.guidance?.restartHint).toBe(
      marketCatalogMessages.en["panels.market.javaPluginUninstallRestartHint"],
    );
    expect(enAdapterUninstall.guidance?.restartHint).not.toContain("JDBC");

    // 6. Preflight impacts for install/upgrade/uninstall are localized in zh-CN, and domainName takes precedence over domainId
    const dmInstallPack = buildDataAdapterMarketZip({ pluginDir: "dm", version: "1.0.0", provides: ["dm"] });
    mocks.postStorage.mockResolvedValueOnce({
      pluginDir: "dm",
      expectedApiVersion: 1,
      providerTypes: ["dm"],
      issues: [
        {
          code: "DATA_ADAPTER_IN_USE",
          message: "Domain '销售域' uses adapter type 'dm' as its active data source.",
          reference: "domain-sales/single",
          resolution: "Delete, migrate, or reconfigure...",
          params: { mode: "single", domainId: "domain-sales", domainName: "销售域", adapterType: "dm", operation: "uninstall" },
        },
      ],
      impacts: [
        {
          code: "DATA_ADAPTER_RESTART_REQUIRED",
          message: "Adapter files will be written to adapters/dm/. Restart data-engine...",
          reference: "dm",
          params: { pluginDir: "dm" },
        },
      ],
    });
    const zhDmInstall = await dataAdapterMarketOwner.preflight({
      actor: zhActor,
      package: dmInstallPack.pack,
      choices: {},
      available: [dmInstallPack.pack.manifest],
    });
    expect(zhDmInstall.issues[0]!.message).toContain("域“销售域”");
    expect(zhDmInstall.issues[0]!.resolution).toContain("域“销售域”");
    expect(zhDmInstall.impacts.map(i => i.message)).toEqual([
      expect.stringContaining("适配器文件将写入 adapters/dm/"),
    ]);
    expect(zhDmInstall.impacts[0]!.message).not.toContain("Adapter files will be written");

    mocks.postStorage.mockResolvedValueOnce({
      pluginDir: "dm",
      providerTypes: ["dm"],
      issues: [],
      impacts: [
        {
          code: "DATA_ADAPTER_REMOVE_DIRECTORY",
          message: "Directory adapters/dm/ will be removed. Restart data-engine to unload the adapter.",
          reference: "dm",
          params: { pluginDir: "dm" },
        },
      ],
    });
    const zhDmUninstall = await dataAdapterMarketOwner.preflightUninstall({
      actor: zhActor,
      installation: dmInstallation,
    });
    expect(zhDmUninstall.impacts[0]!.message).toContain("将移除目录 adapters/dm/");
    expect(zhDmUninstall.impacts[0]!.message).not.toContain("will be removed");

    const ldapInstallPack = buildIdentityPluginMarketZip({ pluginId: "standard-ldap", version: "1.0.0" });
    mocks.postStorage.mockResolvedValueOnce({
      pluginId: "standard-ldap",
      expectedApiVersion: 1,
      providerClasses: ["com.example.ldap.StandardLdapPlugin"],
      configuredInYaml: true,
      configuredCapabilities: ["password"],
      issues: [],
      impacts: [
        {
          code: "IDENTITY_PLUGIN_CONFIG_PRESERVED",
          message: "Existing identity-plugins.yaml entry for 'standard-ldap' will be preserved.",
          reference: "standard-ldap",
          params: { pluginId: "standard-ldap" },
        },
        {
          code: "IDENTITY_PLUGIN_RESTART_REQUIRED",
          message: "Plugin files will be written to identity-plugins/standard-ldap/.",
          reference: "standard-ldap",
          params: { pluginId: "standard-ldap" },
        },
      ],
    });
    const zhLdapInstall = await identityPluginMarketOwner.preflight({
      actor: zhActor,
      package: ldapInstallPack.pack,
      choices: {},
      available: [ldapInstallPack.pack.manifest],
    });
    expect(zhLdapInstall.impacts.map(i => i.message)).toEqual([
      expect.stringContaining("已保留 identity-plugins.yaml 中“standard-ldap”的现有配置"),
      expect.stringContaining("插件文件将写入 identity-plugins/standard-ldap/"),
    ]);

    mocks.postStorage.mockResolvedValueOnce({
      pluginId: "standard-ldap",
      issues: [],
      impacts: [
        {
          code: "IDENTITY_PLUGIN_REMOVE_DIRECTORY",
          message: "Directory identity-plugins/standard-ldap/ will be removed.",
          reference: "standard-ldap",
          params: { pluginId: "standard-ldap" },
        },
      ],
    });
    const zhLdapUninstall = await identityPluginMarketOwner.preflightUninstall({
      actor: zhActor,
      installation: ldapInstallation,
    });
    expect(zhLdapUninstall.impacts[0]!.message).toContain("将移除目录 identity-plugins/standard-ldap/");
    expect(zhLdapUninstall.impacts[0]!.message).not.toContain("will be removed");

    // 7. P1-8: MARKET_SLOT_CONFLICT (unmanaged, occupied, symlink, mismatch) is localized in zh-CN without English passthrough
    mocks.postStorage.mockResolvedValueOnce({
      pluginDir: "dm",
      expectedApiVersion: 1,
      providerTypes: ["dm"],
      issues: [
        {
          code: "MARKET_SLOT_CONFLICT",
          message: "Plugin directory 'dm' already exists as a manually managed directory.",
          reference: "dm",
          params: { kind: "data-adapter", pluginId: "dm", reason: "unmanaged" },
        },
        {
          code: "MARKET_SLOT_CONFLICT",
          message: "Plugin directory 'dm' is already managed by market package other:data-adapter:dm.",
          reference: "dm",
          params: { kind: "data-adapter", pluginId: "dm", existingMarketId: "other:data-adapter:dm", reason: "occupied" },
        },
        {
          code: "MARKET_SLOT_CONFLICT",
          message: "Symbolic link is not a market-managed plugin directory: dm",
          reference: "dm",
          params: { kind: "data-adapter", pluginId: "dm", reason: "symlink" },
        },
        {
          code: "MARKET_SLOT_CONFLICT",
          message: "Plugin directory 'dm' is managed by 'other:data-adapter:dm', not 'example:data-adapter:dm'.",
          reference: "dm",
          params: {
            kind: "data-adapter",
            pluginId: "dm",
            existingMarketId: "other:data-adapter:dm",
            expectedMarketId: "example:data-adapter:dm",
            reason: "mismatch",
          },
        },
      ],
      impacts: [],
    });
    const zhSlotConflicts = await dataAdapterMarketOwner.preflight({
      actor: zhActor,
      package: dmInstallPack.pack,
      choices: {},
      available: [dmInstallPack.pack.manifest],
    });
    expect(zhSlotConflicts.issues.map(i => i.message)).toEqual([
      expect.stringContaining("手工维护目录"),
      expect.stringContaining("已由市场包 other:data-adapter:dm 管理"),
      expect.stringContaining("符号链接"),
      expect.stringContaining("当前由 other:data-adapter:dm 管理，而非 example:data-adapter:dm"),
    ]);
    for (const issue of zhSlotConflicts.issues) {
      expect(issue.message).not.toContain("Plugin directory");
      expect(issue.message).not.toContain("Symbolic link");
    }
  });

  it("keeps all 8 locales in marketCatalogMessages aligned with identical keys and placeholders", () => {
    const locales = Object.keys(marketCatalogMessages) as Array<keyof typeof marketCatalogMessages>;
    expect(locales.sort()).toEqual(["ar", "de", "en", "fr", "it", "ja", "zh-CN", "zh-TW"]);
    const enKeys = Object.keys(marketCatalogMessages.en).sort();
    const placeholders = (text: string) => [...text.matchAll(/\{([a-zA-Z0-9_]+)\}/gu)].map(m => m[1]).sort();
    for (const locale of locales) {
      const bundle = marketCatalogMessages[locale];
      expect(Object.keys(bundle).sort()).toEqual(enKeys);
      for (const key of enKeys) {
        const value = bundle[key as keyof typeof bundle];
        expect(value.trim().length, `${locale}.${key}`).toBeGreaterThan(0);
        expect(placeholders(value), `${locale}.${key} placeholders`).toEqual(
          placeholders(marketCatalogMessages.en[key as keyof typeof marketCatalogMessages.en]),
        );
      }
    }
  });
});
