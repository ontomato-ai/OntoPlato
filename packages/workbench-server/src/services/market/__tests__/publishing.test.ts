import { describe, expect, it } from "vitest";
import {
  createMarketPackage, marketArtifactKey, parseMarketIndex, projectMarketIndexEntry, readMarketPackage,
  verifyMarketArtifact, type MarketIndex, type MarketSource,
} from "../manifest";
import { buildMarketIndex } from "../publishing";

const id = "example:skill:demo";
const version = "1.2.3-rc.1+build.7";
const publicIndex: MarketIndex = { source: "public", entries: [] };
const privateIndex: MarketIndex = { source: "private", entries: [] };
const maintainers = { name: "Example", contact: "https://example.com/contact" };
const noChanges = { maintainers: [], archive: [] };
const publishers = { own: ["example"], public: [] };

function publication(source: MarketSource, publishedVersion = version) {
  const bytes = createMarketPackage(new Map([["SKILL.md", Buffer.from("# Demo")]]), {
    id, kind: "skill", version: publishedVersion, platformRange: "^5.0.0", title: "Demo", description: "Demo skill",
    provides: ["run"], inputs: [], maintainer: maintainers, sourceLevel: "private",
  }, source);
  return { bytes, package: readMarketPackage(bytes) };
}

describe("market index", () => {
  it("uses the exact UTF-8 JSON coordinate, including prerelease and build metadata", () => {
    const key = "000a2894c241de7b69a79c76d26c898b4c949d10404e5cdbe8c91c7625ea80da";
    expect(marketArtifactKey({ id, version })).toBe(key);
    const publicRelease = publication("public");
    const privateRelease = publication("private");
    expect(projectMarketIndexEntry(publicRelease.package.manifest, "public", publicRelease.bytes).versions[0].artifact.path)
      .toBe(`market-${key}/package.zip`);
    expect(projectMarketIndexEntry(privateRelease.package.manifest, "private", privateRelease.bytes).versions[0].artifact.path)
      .toBe(`market-${key}/1.0.0/package.zip`);
  });

  it("validates unique identifiers, versions, kinds, paths and download digests", () => {
    const { bytes, package: { manifest } } = publication("public");
    const entry = projectMarketIndexEntry(manifest, "public", bytes);
    const [release] = entry.versions;
    expect(parseMarketIndex({ ...publicIndex, entries: [entry] }, "public").entries).toEqual([entry]);
    expect(() => parseMarketIndex({ ...publicIndex, entries: [entry, entry] }, "public")).toThrow(/Duplicate market identifier/u);
    expect(() => parseMarketIndex({ ...publicIndex, entries: [{ ...entry, versions: [] }] }, "public")).toThrow();
    expect(() => parseMarketIndex({ ...publicIndex, entries: [{ ...entry, versions: [release, release] }] }, "public"))
      .toThrow(/Duplicate market version/u);
    expect(() => parseMarketIndex({ ...publicIndex, entries: [{ ...entry, kind: "application" }] }, "public"))
      .toThrow(/Kind must match/u);
    const invalidRelease = { ...release, sourceLevel: "public", artifact: { path: "../package.zip", sha256: "SHA256:abcd" } };
    expect(() => parseMarketIndex({ ...publicIndex, entries: [{ ...entry, versions: [invalidRelease] }] }, "public")).toThrow();
    expect(() => parseMarketIndex({ ...publicIndex, entries: [{ ...entry, versions: [{
      ...release, artifact: { ...release.artifact, path: "unexpected/package.zip" },
    }] }] }, "public")).toThrow(/Artifact path must match/u);
  });

  it("takes the source from CI and checks the source on projection, index read and artifact download", () => {
    const { bytes, package: { manifest } } = publication("public");
    expect(manifest.sourceLevel).toBe("public");
    expect(() => projectMarketIndexEntry(manifest, "private", bytes)).toThrow(/expected private/u);
    expect(() => parseMarketIndex(publicIndex, "private")).toThrow(/Expected the private market index/u);
    const [release] = projectMarketIndexEntry(manifest, "public", bytes).versions;
    expect(verifyMarketArtifact(bytes, "public", id, release).manifest).toEqual(manifest);
    expect(() => verifyMarketArtifact(bytes, "private", id, release)).toThrow(/expected private/u);
    expect(() => verifyMarketArtifact(Buffer.concat([bytes, Buffer.from("tampered")]), "public", id, release))
      .toThrow(/download checksum/u);
  });
});

describe("market publication", () => {
  it("keeps published versions immutable after archiving and changing maintainer", () => {
    const previous = buildMarketIndex(publicIndex, [publication("public")], publishers, noChanges);
    const maintainer = { name: "Next", contact: "https://example.com/next" };
    const next = buildMarketIndex(previous, [], publishers, { archive: [{ id, version }], maintainers: [{ id, maintainer }] });
    expect(next.entries[0]).toEqual({
      ...previous.entries[0], maintainer, versions: [{ ...previous.entries[0].versions[0], archived: true }],
    });
    expect(() => buildMarketIndex(next, [publication("public")], publishers, noChanges)).toThrow(/already published/u);
    expect(() => buildMarketIndex(privateIndex, [publication("private")], publishers, noChanges, next))
      .toThrow(/already published/u);
  });

  it("requires authorization in this source and rejects a private publication from a public publisher", () => {
    const absent = { own: [], public: [] };
    expect(() => buildMarketIndex(publicIndex, [publication("public")], absent, noChanges))
      .toThrow(/not registered in the public publisher list/u);
    expect(() => buildMarketIndex(privateIndex, [publication("private")], absent, noChanges))
      .toThrow(/not registered in the private publisher list/u);
    expect(() => buildMarketIndex(privateIndex, [publication("private")], { ...publishers, public: ["example"] }, noChanges))
      .toThrow(/registered in the public publisher list/u);
    expect(buildMarketIndex(privateIndex, [publication("private")], publishers, noChanges).entries[0].id).toBe(id);
  });
});
