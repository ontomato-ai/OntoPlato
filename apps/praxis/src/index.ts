import "dotenv/config";
import { loadConfig, loadLegacyDomainConfig } from "./config.js";
import { createPool } from "./db.js";
import { createDomainAdminRouter } from "./domain-admin.js";
import { DomainProvisioner } from "./domain-provisioner.js";
import { StartupDomainReconciler } from "./domain-reconciler.js";
import { PraxisDomainStore } from "./domain-store.js";
import { PraxisDomains } from "./domains.js";
import { Ledger } from "./ledger.js";
import { createApp } from "./server.js";

const config = loadConfig();
const pool = createPool(config.DATABASE_URL);
const ledger = new Ledger(pool);
const store = new PraxisDomainStore(pool, config.ONTOPRAXIS_SECRET_KEY);
const provisioner = new DomainProvisioner(pool, store);
const domains = new PraxisDomains(ledger, config, { store });
const reconciler = new StartupDomainReconciler({
  dataQueryBaseUrl: config.DATA_QUERY_BASE_URL,
  adminToken: config.ONTOPRAXIS_ADMIN_TOKEN,
  secretKey: config.ONTOPRAXIS_SECRET_KEY,
  store,
  provisioner,
  domains,
});
await domains.initialize(loadLegacyDomainConfig(config));

const app = createApp(ledger, domains, {
  requireCredential: config.ONTOPRAXIS_REQUIRE_CREDENTIAL,
  backgroundSecret: config.ONTOPRAXIS_SECRET_KEY,
  adminToken: config.ONTOPRAXIS_ADMIN_TOKEN,
});
app.use(
  "/internal/domains",
  createDomainAdminRouter({
    adminToken: config.ONTOPRAXIS_ADMIN_TOKEN,
    store,
    provisioner,
    domains,
    ledger,
    defaultLanguage: config.ONTOMATO_LANGUAGE,
  }),
);

const server = app.listen(
  config.PORT,
  config.ONTOPRAXIS_HOST,
  () => {
    console.log(
      `Ontopraxis listening on http://${config.ONTOPRAXIS_HOST}:${config.PORT} (domains ${domains.domainIds.join(", ")})`,
    );
  },
);
domains.start();
reconciler.start();

const stop = async () => {
  reconciler.stop();
  domains.stop();
  server.close();
  await pool.end();
};
process.once("SIGTERM", stop);
process.once("SIGINT", stop);
