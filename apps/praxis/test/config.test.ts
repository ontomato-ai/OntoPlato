import { describe, expect, it } from "vitest";
import { loadConfig, loadLegacyDomainConfig } from "../src/config.js";
import { provisionDomainSchema } from "../src/domain-provisioner.js";

describe("Praxis configuration", () => {
  it("loads single-domain fallback without platform user credentials", () => {
    const config = loadConfig({
      DATABASE_URL: "postgresql://unused",
      DATA_QUERY_BASE_URL: "http://data-engine:18087",
      ONTOMATO_DOMAIN_ID: "domain-1",
      ONTOPRAXIS_READER_ROLE: "ontopraxis_reader",
      ONTOPRAXIS_READER_PASSWORD: "reader-secret",
    });
    expect(config.DATA_QUERY_BASE_URL).toBe("http://data-engine:18087");
    expect(loadLegacyDomainConfig(config)).toEqual({
      domainId: "domain-1",
      singleSubject: null,
      readerRole: "ontopraxis_reader",
      readerPassword: "reader-secret",
    });
  });

  it("treats empty Compose variables as unset", () => {
    const config = loadConfig({
      DATABASE_URL: "postgresql://unused",
      DATA_QUERY_BASE_URL: "",
      ONTOMATO_LANGUAGE: "",
      ONTOMATO_DOMAIN_ID: "",
      ONTOPRAXIS_READER_ROLE: "",
      ONTOPRAXIS_READER_PASSWORD: "",
      ONTOPRAXIS_ADMIN_TOKEN: "",
      ONTOPRAXIS_SECRET_KEY: "",
    });

    expect(config.DATA_QUERY_BASE_URL).toBeUndefined();
    expect(config.ONTOMATO_LANGUAGE).toBe("zh-CN");
    expect(config.ONTOMATO_DOMAIN_ID).toBeUndefined();
    expect(config.ONTOPRAXIS_ADMIN_TOKEN).toBeUndefined();
    expect(config.ONTOPRAXIS_SECRET_KEY).toBeUndefined();
    expect(loadLegacyDomainConfig(config)).toBeNull();
  });

  it("requires a real master key for stored domain config", () => {
    expect(() =>
      loadConfig({
        DATABASE_URL: "postgresql://unused",
        ONTOPRAXIS_SECRET_KEY: "short",
      }),
    ).toThrow();
    expect(
      loadConfig({
        DATABASE_URL: "postgresql://unused",
        ONTOPRAXIS_SECRET_KEY: "0123456789abcdef",
      }).ONTOPRAXIS_SECRET_KEY,
    ).toBe("0123456789abcdef");
  });

  it("uses the configured Ontomato request language", () => {
    expect(loadConfig({
      DATABASE_URL: "postgresql://unused",
      ONTOMATO_LANGUAGE: "ja",
    }).ONTOMATO_LANGUAGE).toBe("ja");
  });

  it("accepts empty provisioning payload and rejects platform user passwords", () => {
    expect(provisionDomainSchema.parse({})).toEqual({});
    expect(() =>
      provisionDomainSchema.parse({ loginCode: "admin", password: "admin" }),
    ).toThrow();
  });
});
