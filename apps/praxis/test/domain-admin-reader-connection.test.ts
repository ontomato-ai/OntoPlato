import http from "node:http";
import express from "express";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createDomainAdminRouter } from "../src/domain-admin.js";
import type { DomainProvisioner } from "../src/domain-provisioner.js";
import type { PraxisDomainStore, StoredPraxisDomain } from "../src/domain-store.js";
import type { PraxisDomains } from "../src/domains.js";

const servers: http.Server[] = [];

afterEach(async () => {
  await Promise.all(servers.splice(0).map((server) => new Promise<void>((resolve, reject) => {
    server.close((error) => (error ? reject(error) : resolve()));
  })));
});

async function start(store: {
  get: (domainId: string) => Promise<StoredPraxisDomain | null>;
  databaseName: () => Promise<string>;
}) {
  const app = express();
  app.use(express.json());
  app.use(
    "/internal/domains",
    createDomainAdminRouter({
      adminToken: "secret-admin",
      store: store as unknown as PraxisDomainStore,
      provisioner: {} as unknown as DomainProvisioner,
      domains: {} as unknown as PraxisDomains,
    }),
  );
  const server = app.listen(0, "127.0.0.1");
  servers.push(server);
  await new Promise<void>((resolve) => server.once("listening", resolve));
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("server did not listen");
  return `http://127.0.0.1:${address.port}`;
}

const activeDomain = {
  domainId: "domain-a",
  schemaName: "ledger_domain_a",
  status: "active",
  readerRole: "ontopraxis_reader_domain_a",
  revision: 2,
  lastError: null,
  config: {
    domainId: "domain-a",
    singleSubject: null,
    readerRole: "ontopraxis_reader_domain_a",
    readerPassword: "reader-secret",
  },
} satisfies StoredPraxisDomain;

describe("GET /internal/domains/:domainId/reader-connection", () => {
  it("requires the internal admin token and returns the stored active reader credentials", async () => {
    const store = {
      get: vi.fn(async () => activeDomain),
      databaseName: vi.fn(async () => "data_agent"),
    };
    const base = await start(store);

    const unauthorized = await fetch(
      `${base}/internal/domains/domain-a/reader-connection`,
    );
    expect(unauthorized.status).toBe(401);

    const response = await fetch(
      `${base}/internal/domains/domain-a/reader-connection`,
      { headers: { "x-ontopraxis-admin-token": "secret-admin" } },
    );
    expect(response.status).toBe(200);
    await expect(response.json()).resolves.toEqual({
      domainId: "domain-a",
      schemaName: "ledger_domain_a",
      database: "data_agent",
      readerRole: "ontopraxis_reader_domain_a",
      readerPassword: "reader-secret",
    });
  });

  it("refuses a registered domain that is not active", async () => {
    const store = {
      get: vi.fn(async () => ({ ...activeDomain, status: "failed" as const })),
      databaseName: vi.fn(async () => "data_agent"),
    };
    const base = await start(store);

    const response = await fetch(
      `${base}/internal/domains/domain-a/reader-connection`,
      { headers: { "x-ontopraxis-admin-token": "secret-admin" } },
    );
    expect(response.status).toBe(409);
    await expect(response.json()).resolves.toEqual({
      error: "Domain is failed, not active",
    });
  });
});
