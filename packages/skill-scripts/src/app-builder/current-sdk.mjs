import { readFile, realpath } from "node:fs/promises";
import { resolve, sep } from "node:path";
import { pathToFileURL } from "node:url";

export function currentSdkClient({ workbenchUrl, headers }) {
  async function get(url) {
    const response = await fetch(url, { headers, redirect: "error" });
    if (!response.ok) {
      throw new Error(`GET ${url} failed: ${response.status} ${await response.text()}`);
    }
    return response;
  }

  function read(release, relativePath) {
    const sdkPath = release.sdkBasePath.slice(release.publicBasePath.length);
    const base = new URL(workbenchUrl);
    base.pathname = `${base.pathname.replace(/\/$/u, "")}${sdkPath}/`;
    const url = new URL(relativePath, base);
    if (url.origin !== base.origin || !url.pathname.startsWith(base.pathname)) {
      throw new Error(`Path is outside the current SDK: ${relativePath}`);
    }
    return get(url);
  }

  const packages = new Map();
  const domainMembers = new Map();
  return {
    componentPackage(name, checks) {
      if (!checks.componentPackageNameSchema) throw new Error("This SDK release does not declare component packages");
      const packageName = checks.componentPackageNameSchema.parse(name);
      if (!packages.has(packageName)) {
        const url = `${workbenchUrl}${checks.COMPONENT_PACKAGES_PATH}/${encodeURIComponent(packageName)}`;
        packages.set(packageName, get(url).then(response => response.json()).then(value => {
          const declaration = checks.componentPackageResponseSchema.parse(value);
          if (declaration.name !== packageName) throw new Error(`Expected component package '${packageName}'`);
          return declaration;
        }));
      }
      return packages.get(packageName);
    },
    async domainComponentPackages(componentIds, checks) {
      if (!checks.DOMAIN_COMPONENT_PACKAGE_PATHS || !checks.domainPackageResolveResponseSchema) {
        throw new Error("This SDK release does not declare domain component package resolution");
      }
      const missing = [...new Set(componentIds)].filter(id => !domainMembers.has(id));
      if (missing.length) {
        const url = `${workbenchUrl}${checks.DOMAIN_COMPONENT_PACKAGE_PATHS.resolve}`;
        for (let offset = 0; offset < missing.length; offset += 200) {
          const batch = missing.slice(offset, offset + 200);
          const payload = checks.domainPackageResolveRequestSchema.parse({ componentIds: batch });
          const response = await fetch(url, {
            method: "POST",
            headers: { ...headers, Accept: "application/json", "Content-Type": "application/json" },
            body: JSON.stringify(payload),
            redirect: "error",
          });
          if (!response.ok) {
            throw new Error(`POST ${url} failed: ${response.status} ${await response.text()}`);
          }
          const parsed = checks.domainPackageResolveResponseSchema.parse(await response.json());
          for (const pkg of parsed.packages) {
            for (const component of pkg.components) {
              domainMembers.set(checks.packageComponentId("domain", component.componentId), component);
            }
          }
          for (const id of batch) {
            if (!domainMembers.has(id)) domainMembers.set(id, null);
          }
        }
      }
      return new Map(componentIds.map(id => [id, domainMembers.get(id) ?? null]));
    },
    async componentCatalogue(query, checks) {
      if (!checks.COMPONENT_CATALOGUE_PATH || !checks.componentCatalogueResponseSchema) {
        throw new Error("This SDK release does not declare the component catalogue endpoint");
      }
      const params = new URLSearchParams();
      if (query?.search !== undefined && query.search !== null) params.set("search", String(query.search));
      if (query?.offset !== undefined && query.offset !== null) params.set("offset", String(query.offset));
      if (query?.limit !== undefined && query.limit !== null) params.set("limit", String(query.limit));
      const suffix = params.size ? `?${params}` : "";
      const json = await (await get(`${workbenchUrl}${checks.COMPONENT_CATALOGUE_PATH}${suffix}`)).json();
      return checks.componentCatalogueResponseSchema.parse(json);
    },
    async current() {
      return (await get(`${workbenchUrl}/api/apps-sdk/current`)).json();
    },
    read,
    async check(release) {
      const checkFile = release.checkPath.slice(release.sdkBasePath.length + 1);
      const bytes = await (await read(release, checkFile)).arrayBuffer();
      // The SDK publishes one self-contained Node module. Workspace sources are only read as text.
      return import(`data:text/javascript;base64,${Buffer.from(bytes).toString("base64")}`);
    },
    async components(release) {
      const file = release.componentsPath.slice(release.sdkBasePath.length + 1);
      return (await read(release, file)).json();
    },
  };
}

export async function installedPanelSdk(directory) {
  let root = resolve(directory);
  try {
    await readFile(resolve(root, "sdk.json"), "utf8");
  } catch (error) {
    if (error?.code !== "ENOENT") throw error;
    const current = JSON.parse(await readFile(resolve(root, "current.json"), "utf8"));
    root = resolve(root, current.version);
  }
  const prefix = root.endsWith(sep) ? root : root + sep;
  const releaseFile = file => {
    const location = resolve(root, file);
    if (!location.startsWith(prefix)) throw new Error(`Path is outside the installed SDK: ${file}`);
    return location;
  };
  const manifest = JSON.parse(await readFile(releaseFile("sdk.json"), "utf8"));
  const [checks, components] = await Promise.all([
    import(pathToFileURL(releaseFile(manifest.check)).href),
    readFile(releaseFile(manifest.components), "utf8"),
  ]);
  return { checks, catalogue: JSON.parse(components), version: manifest.version };
}

export async function readLocalComponentPackages(directories, checks) {
  const packages = new Map();
  if (directories.length && !checks.componentPackageManifestSchema) {
    throw new Error("This SDK release does not declare component packages");
  }
  for (const directory of directories) {
    const root = await realpath(directory);
    const read = async file => {
      const location = await realpath(resolve(root, file));
      const prefix = root.endsWith(sep) ? root : root + sep;
      if (!location.startsWith(prefix)) throw new Error(`Declaration is outside the package: ${file}`);
      return JSON.parse(await readFile(location, "utf8"));
    };
    try {
      const { ontomato, ...identity } = checks.componentPackageManifestSchema.parse(await read("package.json"));
      const { components, ...modules } = ontomato;
      const declaration = checks.componentPackageDeclarationSchema.parse({
        ...identity, ...modules, components: await read(components),
      });
      if (packages.has(declaration.name)) throw new Error(`Supply one release of package '${declaration.name}'`);
      packages.set(declaration.name, declaration);
    } catch (error) {
      throw new Error(`${root}: ${error.message}`, { cause: error });
    }
  }
  return packages;
}
