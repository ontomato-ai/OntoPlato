import { describe, expect, it } from "vitest";
import { loadConfig, loadLegacyDomainConfig } from "../src/config.js";

describe("Praxis configuration", () => {
  it("keeps the legacy single-domain environment working", () => {
    const config = loadConfig({
      DATABASE_URL: "postgresql://unused",
      ONTOMATO_DOMAIN_ID: "domain-1",
      ONTOMATO_LOGIN_CODE: "service",
      ONTOMATO_PASSWORD: "secret",
      ONTOPRAXIS_READER_ROLE: "ontopraxis_reader",
      ONTOPRAXIS_READER_PASSWORD: "reader-secret",
    });
    expect(loadLegacyDomainConfig(config)).toEqual(
      expect.objectContaining({
        domainId: "domain-1",
        loginCode: "service",
        password: "secret",
        readerRole: "ontopraxis_reader",
        readerPassword: "reader-secret",
      }),
    );
  });

  it("treats empty Compose variables as unset", () => {
    const config = loadConfig({
      DATABASE_URL: "postgresql://unused",
      ONTOMATO_DOMAIN_ID: "",
      ONTOMATO_LOGIN_CODE: "",
      ONTOMATO_PASSWORD: "",
      ONTOMATO_PRINCIPAL_CREDENTIALS: "",
      ONTOPRAXIS_READER_ROLE: "",
      ONTOPRAXIS_READER_PASSWORD: "",
      ONTOPRAXIS_ADMIN_TOKEN: "",
      ONTOPRAXIS_SECRET_KEY: "",
    });

    expect(config.ONTOMATO_DOMAIN_ID).toBeUndefined();
    expect(config.ONTOMATO_LOGIN_CODE).toBe("test");
    expect(config.ONTOMATO_PASSWORD).toBe("admin");
    expect(config.ONTOPRAXIS_ADMIN_TOKEN).toBeUndefined();
    expect(config.ONTOPRAXIS_SECRET_KEY).toBeUndefined();
    expect(loadLegacyDomainConfig(config)).toBeNull();
  });

  it("requires a real master key for stored domain credentials", () => {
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
});
