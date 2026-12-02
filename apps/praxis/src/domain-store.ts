import type { DomainConfig } from "./config.js";
import type { Db } from "./db.js";
import { ledgerSchemaForDomain } from "./registry.js";
import { openJson, sealJson } from "./secret-box.js";

export type PraxisDomainStatus =
  | "provisioning"
  | "active"
  | "disabled"
  | "failed";

export interface StoredPraxisDomain {
  domainId: string;
  schemaName: string;
  status: PraxisDomainStatus;
  readerRole: string | null;
  revision: number;
  lastError: string | null;
  config: DomainConfig;
}

export interface PraxisDomainMetadata {
  domainId: string;
  schemaName: string;
  status: PraxisDomainStatus;
  readerRole: string | null;
  revision: number;
  lastError: string | null;
}

interface DomainRow {
  domain_id: string;
  schema_name: string;
  status: PraxisDomainStatus;
  reader_role: string | null;
  config_ciphertext: string;
  revision: string | number;
  last_error: string | null;
}

export class PraxisDomainStore {
  constructor(
    private readonly db: Db,
    private readonly secretKey: string | undefined,
  ) {}

  async listActive(): Promise<StoredPraxisDomain[]> {
    const rows = await this.db.query<DomainRow>(
      `SELECT domain_id, schema_name, status, reader_role, config_ciphertext, revision, last_error
         FROM control.praxis_domain
        WHERE status = 'active'
        ORDER BY domain_id`,
    );
    return rows.rows.map((row) => this.decode(row));
  }

  async list(): Promise<PraxisDomainMetadata[]> {
    const rows = await this.db.query<DomainRow>(
      `SELECT domain_id, schema_name, status, reader_role, config_ciphertext, revision, last_error
         FROM control.praxis_domain
        ORDER BY domain_id`,
    );
    return rows.rows.map((row) => ({
      domainId: row.domain_id,
      schemaName: row.schema_name,
      status: row.status,
      readerRole: row.reader_role,
      revision: Number(row.revision),
      lastError: row.last_error,
    }));
  }

  async get(domainId: string): Promise<StoredPraxisDomain | null> {
    const rows = await this.db.query<DomainRow>(
      `SELECT domain_id, schema_name, status, reader_role, config_ciphertext, revision, last_error
         FROM control.praxis_domain
        WHERE domain_id = $1`,
      [domainId],
    );
    const row = rows.rows[0];
    return row ? this.decode(row) : null;
  }

  async getActive(domainId: string): Promise<StoredPraxisDomain | null> {
    const record = await this.get(domainId);
    return record?.status === "active" ? record : null;
  }

  async saveProvisioning(config: DomainConfig): Promise<void> {
    const sealed = this.seal(config);
    await this.db.query(
      `INSERT INTO control.praxis_domain
         (domain_id, schema_name, status, reader_role, config_ciphertext, revision)
       VALUES ($1,$2,'provisioning',$3,$4,1)
       ON CONFLICT (domain_id) DO UPDATE SET
         schema_name = EXCLUDED.schema_name,
         status = 'provisioning',
         reader_role = EXCLUDED.reader_role,
         config_ciphertext = EXCLUDED.config_ciphertext,
         revision = control.praxis_domain.revision + 1,
         last_error = NULL,
         updated_at = now()`,
      [
        config.domainId,
        ledgerSchemaForDomain(config.domainId),
        config.readerRole,
        sealed,
      ],
    );
  }

  async markActive(domainId: string): Promise<StoredPraxisDomain> {
    const rows = await this.db.query<DomainRow>(
      `UPDATE control.praxis_domain
          SET status = 'active',
              revision = revision + 1,
              last_error = NULL,
              updated_at = now()
        WHERE domain_id = $1
        RETURNING domain_id, schema_name, status, reader_role, config_ciphertext, revision, last_error`,
      [domainId],
    );
    const row = rows.rows[0];
    if (!row) throw new Error(`Praxis domain ${domainId} is not registered`);
    return this.decode(row);
  }

  async markFailed(domainId: string, error: string): Promise<void> {
    await this.db.query(
      `UPDATE control.praxis_domain
          SET status = 'failed',
              revision = revision + 1,
              last_error = $2,
              updated_at = now()
        WHERE domain_id = $1`,
      [domainId, error.slice(0, 4000)],
    );
  }

  async disable(domainId: string): Promise<void> {
    const result = await this.db.query(
      `UPDATE control.praxis_domain
          SET status = 'disabled',
              revision = revision + 1,
              last_error = NULL,
              updated_at = now()
        WHERE domain_id = $1`,
      [domainId],
    );
    if ((result.rowCount ?? 0) === 0) {
      throw new Error(`Praxis domain ${domainId} is not registered`);
    }
  }

  private seal(config: DomainConfig): string {
    if (!this.secretKey) {
      throw new Error("ONTOPRAXIS_SECRET_KEY is required to register a Praxis domain");
    }
    return sealJson(config, this.secretKey);
  }

  private decode(row: DomainRow): StoredPraxisDomain {
    if (!this.secretKey) {
      throw new Error("ONTOPRAXIS_SECRET_KEY is required to read registered Praxis domains");
    }
    const raw = openJson<DomainConfig>(row.config_ciphertext, this.secretKey);
    if (raw.domainId !== row.domain_id) {
      throw new Error(`Stored Praxis domain ${row.domain_id} contains a different domainId`);
    }
    const config: DomainConfig = {
      domainId: raw.domainId,
      singleSubject: raw.singleSubject ?? null,
      readerRole: raw.readerRole ?? null,
      readerPassword: raw.readerPassword ?? null,
    };
    return {
      domainId: row.domain_id,
      schemaName: row.schema_name,
      status: row.status,
      readerRole: row.reader_role,
      revision: Number(row.revision),
      lastError: row.last_error,
      config,
    };
  }
}
