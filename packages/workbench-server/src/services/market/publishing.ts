import {
  compareMarketVersions, MarketPackageError, parseMarketIndex, projectMarketIndexEntry,
  type MarketIndex, type MarketIndexChanges, type MarketPackage,
} from "./manifest";

export interface MarketPublication {
  package: MarketPackage;
  bytes: Buffer;
}

export interface MarketPublishers {
  own: readonly string[];
  public: readonly string[];
}

export function buildMarketIndex(
  previous: MarketIndex, publications: readonly MarketPublication[], publishers: MarketPublishers,
  changes: MarketIndexChanges, publicIndex?: MarketIndex,
): MarketIndex {
  const { source } = previous;
  const entries = new Map(previous.entries.map(entry => [entry.id, { ...entry, versions: [...entry.versions] }]));
  const ownPublishers = new Set(publishers.own);
  const publicPublishers = new Set(publishers.public);
  const publicEntries = new Map(publicIndex?.entries.map(entry => [entry.id, entry.versions]));
  for (const publication of publications) {
    const { manifest } = publication.package;
    const { id, version } = manifest;
    const existing = entries.get(id);
    if (existing?.versions.some(item => item.version === version) ||
        publicEntries.get(id)?.some(item => item.version === version)) {
      throw new MarketPackageError(`Market version is already published: ${id}@${version}`);
    }
    const [publisher] = id.split(":");
    if (!ownPublishers.has(publisher)) {
      throw new MarketPackageError(`Publisher ${publisher} is not registered in the ${source} publisher list`);
    }
    if (source === "private" && publicPublishers.has(publisher)) {
      throw new MarketPackageError(`Publisher ${publisher} is registered in the public publisher list`);
    }
    const projected = projectMarketIndexEntry(manifest, source, publication.bytes);
    if (existing) {
      existing.versions.push(...projected.versions);
      existing.versions.sort((left, right) => compareMarketVersions(right.version, left.version));
    } else {
      entries.set(id, projected);
    }
  }
  for (const { id, maintainer } of changes.maintainers) {
    const entry = entries.get(id);
    if (!entry) throw new MarketPackageError(`Cannot change maintainer for unknown market identifier: ${id}`);
    entry.maintainer = maintainer;
  }
  for (const { id, version } of changes.archive) {
    const entry = entries.get(id);
    const position = entry?.versions.findIndex(item => item.version === version) ?? -1;
    if (!entry || position === -1) throw new MarketPackageError(`Cannot archive unknown market version: ${id}@${version}`);
    entry.versions[position] = { ...entry.versions[position], archived: true };
  }
  return parseMarketIndex({ source, entries: [...entries.values()] }, source);
}
