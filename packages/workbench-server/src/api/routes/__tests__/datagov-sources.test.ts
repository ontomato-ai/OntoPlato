import { describe, expect, it } from "vitest";
import { toSourceCatalog } from "../datagov-sources";

describe("governance connection projection", () => {
  it("reports one connection for a single-adapter domain", () => {
    expect(toSourceCatalog({ data: { dataAdapter: "postgresql" } })).toEqual([{ id: "domain", adapterType: "postgresql" }]);
  });

  it("keeps only identifiers and adapter kinds for multi-source domains", () => {
    expect(toSourceCatalog({ data: { dataAdapter: "multi", multiDataSource: { dataSources: [
      { id: "warehouse", adapterType: "postgresql", host: "secret-host", password: "secret" },
      { id: "files", adapterType: "excel" },
    ] } } })).toEqual([{ id: "warehouse", adapterType: "postgresql" }, { id: "files", adapterType: "excel" }]);
  });

  it("returns nothing when the domain has no adapter", () => {
    expect(toSourceCatalog({ data: {} })).toEqual([]);
    expect(toSourceCatalog(null)).toEqual([]);
  });

  it("refuses duplicates, nested multi adapters and malformed identifiers", () => {
    expect(() => toSourceCatalog({ data: { dataAdapter: "multi", multiDataSource: { dataSources: [
      { id: "a", adapterType: "postgresql" }, { id: "a", adapterType: "excel" },
    ] } } })).toThrow(/Invalid multi-source entry/);
    expect(() => toSourceCatalog({ data: { dataAdapter: "multi", multiDataSource: { dataSources: [
      { id: "a", adapterType: "multi" },
    ] } } })).toThrow(/Invalid multi-source entry/);
    expect(() => toSourceCatalog({ data: { dataAdapter: "Multi" } })).toEqual([]);
  });
});
