import { describe, expect, it, vi } from "vitest";
import { loadConfig } from "../src/config.js";
import {
  DomainMismatchError,
  DomainNotConfiguredError,
  DomainRequiredError,
  PraxisDomains,
} from "../src/domains.js";
import type { Ledger } from "../src/ledger.js";

function setup() {
  const domainForRun = vi.fn(async (runId: string) => {
    if (runId === "run-a") return "domain-a";
    if (runId === "run-b") return "domain-b";
    throw new Error(`Run not found: ${runId}`);
  });
  const domainForStep = vi.fn(async (stepId: string) => {
    if (stepId === "step-a") return "domain-a";
    if (stepId === "step-b") return "domain-b";
    throw new Error(`Step not found: ${stepId}`);
  });
  const ledger = {
    registry: { domainForRun, domainForStep },
  } as unknown as Ledger;
  const config = loadConfig({
    DATABASE_URL: "postgresql://unused",
  });
  return {
    domains: new PraxisDomains(ledger, config, {
      initial: [
        {
          domainId: "domain-a",
          loginCode: "service-a",
          password: "a",
          executorFallback: "deny",
          singleSubject: null,
          readerRole: null,
          readerPassword: null,
        },
        {
          domainId: "domain-b",
          loginCode: "service-b",
          password: "b",
          executorFallback: "deny",
          singleSubject: null,
          readerRole: null,
          readerPassword: null,
        },
      ],
    }),
    domainForRun,
    domainForStep,
  };
}

describe("PraxisDomains", () => {
  it("requires a domain header when several domains are configured", async () => {
    const { domains } = setup();
    await expect(domains.resolve(null)).rejects.toBeInstanceOf(DomainRequiredError);
    await expect(domains.resolve("domain-b")).resolves.toMatchObject({
      domainId: "domain-b",
    });
  });

  it("uses the control-plane index for run and step resources", async () => {
    const { domains, domainForRun, domainForStep } = setup();
    await expect(domains.resolve(null, { runId: "run-a" })).resolves.toMatchObject({
      domainId: "domain-a",
    });
    await expect(domains.resolve(null, { stepId: "step-b" })).resolves.toMatchObject({
      domainId: "domain-b",
    });
    expect(domainForRun).toHaveBeenCalledWith("run-a");
    expect(domainForStep).toHaveBeenCalledWith("step-b");
  });

  it("rejects a header that disagrees with the indexed owner", async () => {
    const { domains } = setup();
    await expect(
      domains.resolve("domain-a", { runId: "run-b" }),
    ).rejects.toBeInstanceOf(DomainMismatchError);
  });

  it("rejects resources whose domain is not configured in this process", async () => {
    const config = loadConfig({
      DATABASE_URL: "postgresql://unused",
    });
    const ledger = {
      registry: {
        domainForRun: async () => "domain-b",
        domainForStep: async () => "domain-b",
      },
    } as unknown as Ledger;
    const domains = new PraxisDomains(ledger, config, {
      initial: [
        {
          domainId: "domain-a",
          loginCode: "service-a",
          password: "a",
          executorFallback: "deny",
          singleSubject: null,
          readerRole: null,
          readerPassword: null,
        },
      ],
    });
    await expect(
      domains.resolve(null, { runId: "run-b" }),
    ).rejects.toBeInstanceOf(DomainNotConfiguredError);
  });

  it("keeps the legacy 5.0 domain while registered domains load from the table", async () => {
    const config = loadConfig({ DATABASE_URL: "postgresql://unused" });
    const store = {
      listActive: async () => [
        {
          domainId: "table-domain",
          schemaName: "ledger_table_domain",
          status: "active",
          readerRole: "reader_table",
          revision: 2,
          lastError: null,
          config: {
            domainId: "table-domain",
            loginCode: "table-admin",
            password: "table-password",
            executorFallback: "deny",
            singleSubject: null,
            readerRole: "reader_table",
            readerPassword: "reader-password",
          },
        },
      ],
      getActive: async () => null,
    };
    const domains = new PraxisDomains(
      { registry: {} } as unknown as Ledger,
      config,
      { store: store as never },
    );

    await domains.initialize({
      domainId: "legacy-domain",
      loginCode: "legacy-admin",
      password: "legacy-password",
      executorFallback: "deny",
      singleSubject: null,
      readerRole: null,
      readerPassword: null,
    });

    expect([...domains.domainIds].sort()).toEqual(["legacy-domain", "table-domain"]);
  });
});
