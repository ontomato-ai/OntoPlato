import { createHash, randomBytes, randomUUID } from "node:crypto";
import type { PoolClient } from "pg";
import {
  APPLICATION_FILE_JSON_MAX_BYTES, APPLICATION_FILE_MAX_BYTES, APPLICATION_FILE_RESOURCE_TTL_SECONDS,
  applicationFilePathSchema, applicationFilePrefixSchema,
  type ApplicationFileMetadata, type ApplicationFileList, type ApplicationFileWriteOptions,
} from "@ontomato/contracts/application-files";
import { getPostgresPool as db, qualifiedTable as t } from "../../infrastructure/postgres";
import { transaction } from "../../infrastructure/postgres-transaction";
import { HttpError } from "../../utils/errors";

export interface FileScope { domainId: string; appId: string; userId: string }
type Row = { path: string; revision: string; size: string | number; mime: string; updated_at: Date; bytes: Buffer };
const scopeValues = (scope: FileScope) => [scope.domainId, scope.appId, scope.userId];
const where = "domain_id=$1 AND app_id=$2 AND owner_id=$3";
const fields = "path,revision,size,mime,updated_at";
const metadata = (row: Row): ApplicationFileMetadata => ({
  path: row.path, type: "file", revision: row.revision, size: Number(row.size), mime: row.mime,
  modifiedAt: new Date(row.updated_at).toISOString(),
});
const refusal = (status: number, code: string, message: string): never => { throw new HttpError(status, message, code); };
const digest = (value: string) => createHash("sha256").update(value).digest("hex");
function quota(name: string, fallback: number): number {
  const value = process.env[name];
  if (value === undefined) return fallback;
  const parsed = Number(value);
  if (!Number.isSafeInteger(parsed) || parsed < APPLICATION_FILE_MAX_BYTES) throw new Error(`Invalid ${name}`);
  return parsed;
}
function pathValue(value: string) { return applicationFilePathSchema.parse(value); }
function location(value: string) {
  return value.endsWith("/") ? applicationFilePrefixSchema.parse(value).slice(0, -1) : pathValue(value);
}
async function locked<T>(scope: FileScope, operation: (client: PoolClient) => Promise<T>): Promise<T> {
  return transaction(async client => {
    // Serialize quota changes across this person's applications, including concurrent server instances.
    await client.query("SELECT pg_advisory_xact_lock(hashtextextended($1,0))", [JSON.stringify([scope.domainId, scope.userId, "application-files"])]);
    await client.query(`INSERT INTO ${t("application_file_spaces")} (domain_id,app_id,owner_id) VALUES($1,$2,$3) ON CONFLICT DO NOTHING`, scopeValues(scope));
    return operation(client);
  });
}
async function account(client: PoolClient, scope: FileScope, delta: number) {
  const app = Number((await client.query(`SELECT used_bytes FROM ${t("application_file_spaces")} WHERE ${where}`, scopeValues(scope))).rows[0].used_bytes);
  const total = Number((await client.query(`SELECT COALESCE(sum(used_bytes),0) AS total FROM ${t("application_file_spaces")} WHERE domain_id=$1 AND owner_id=$2`, [scope.domainId, scope.userId])).rows[0].total);
  if (delta > 0 && (app + delta > quota("APPLICATION_FILES_APP_QUOTA_BYTES", 1024 ** 3)
    || total + delta > quota("APPLICATION_FILES_USER_QUOTA_BYTES", 5 * 1024 ** 3)))
    refusal(413, "FILE_QUOTA_EXCEEDED", "The personal file quota would be exceeded");
  await client.query(`UPDATE ${t("application_file_spaces")} SET used_bytes=used_bytes+$4 WHERE ${where}`, [...scopeValues(scope), delta]);
}
async function noPathCollision(client: PoolClient, scope: FileScope, path: string) {
  const parents = path.split("/").slice(0, -1).map((_, index, parts) => parts.slice(0, index + 1).join("/"));
  const collision = await client.query(`SELECT 1 FROM ${t("application_files")} WHERE ${where}
    AND (path=ANY($4::text[]) OR starts_with(path,$5)) LIMIT 1`, [...scopeValues(scope), parents, `${path}/`]);
  if (collision.rowCount) refusal(409, "FILE_PATH_CONFLICT", "A file and a directory cannot occupy the same path");
}

export const applicationFilesStore = {
  async read(scope: FileScope, rawPath: string, content = true) {
    const path = pathValue(rawPath);
    const row = (await db().query<Row>(`SELECT ${fields}${content ? ",bytes" : ""} FROM ${t("application_files")} WHERE ${where} AND path=$4`, [...scopeValues(scope), path])).rows[0];
    if (!row) return refusal(404, "FILE_NOT_FOUND", "File not found");
    return { metadata: metadata(row), bytes: row.bytes };
  },
  async write(scope: FileScope, rawPath: string, bytes: Buffer, mime: string, condition: ApplicationFileWriteOptions) {
    const path = pathValue(rawPath);
    const maxBytes = path.toLowerCase().endsWith(".json") ? APPLICATION_FILE_JSON_MAX_BYTES : APPLICATION_FILE_MAX_BYTES;
    if (bytes.length > maxBytes) refusal(413, "FILE_TOO_LARGE", `File exceeds ${maxBytes} bytes`);
    return locked(scope, async client => {
      const old = (await client.query<Row>(`SELECT ${fields} FROM ${t("application_files")} WHERE ${where} AND path=$4`, [...scopeValues(scope), path])).rows[0];
      if (("ifNoneMatch" in condition && old) || ("ifMatch" in condition && old?.revision !== condition.ifMatch))
        refusal(412, "FILE_REVISION_CONFLICT", "The file changed; read its current version before saving");
      await noPathCollision(client, scope, path);
      await account(client, scope, bytes.length - Number(old?.size ?? 0));
      const row = (await client.query<Row>(`INSERT INTO ${t("application_files")}
        (domain_id,app_id,owner_id,path,revision,mime,size,bytes) VALUES($1,$2,$3,$4,$5,$6,$7,$8)
        ON CONFLICT (domain_id,app_id,owner_id,path) DO UPDATE
        SET revision=EXCLUDED.revision,mime=EXCLUDED.mime,size=EXCLUDED.size,bytes=EXCLUDED.bytes,updated_at=clock_timestamp()
        RETURNING ${fields}`, [...scopeValues(scope), path, randomUUID(), mime, bytes.length, bytes])).rows[0];
      return metadata(row);
    });
  },
  async list(scope: FileScope, prefix: string, cursor: string | undefined, limit: number): Promise<ApplicationFileList> {
    applicationFilePrefixSchema.parse(prefix);
    let after = "";
    if (cursor) {
      try {
        const parsed = JSON.parse(Buffer.from(cursor, "base64url").toString()) as { scope: string[]; prefix: string; after: string };
        if (JSON.stringify(parsed.scope) !== JSON.stringify(scopeValues(scope)) || parsed.prefix !== prefix || typeof parsed.after !== "string") throw new Error();
        after = parsed.after;
      } catch { refusal(400, "INVALID_FILE_CURSOR", "The cursor does not belong to this directory"); }
    }
    // Return direct children only; model bytes never enter a directory listing.
    const rows = (await db().query<Row & { entry: string; directory: boolean }>(`WITH children AS (
      SELECT ${fields}, substring(path from char_length($4)+1) AS relative FROM ${t("application_files")}
      WHERE ${where} AND starts_with(path,$4)
    ), entries AS (
      SELECT DISTINCT ON (entry COLLATE "C") * FROM (
        SELECT ${fields}, position('/' in relative)>0 AS directory,
          $4 || split_part(relative,'/',1) || CASE WHEN position('/' in relative)>0 THEN '/' ELSE '' END AS entry,
          max(updated_at) OVER (PARTITION BY split_part(relative,'/',1)) AS child_modified
        FROM children
      ) grouped ORDER BY entry COLLATE "C", path COLLATE "C"
    ) SELECT *,child_modified AS updated_at FROM entries WHERE entry COLLATE "C" > $5 COLLATE "C"
      ORDER BY entry COLLATE "C" LIMIT $6`, [...scopeValues(scope), prefix, after, limit + 1])).rows;
    const page = rows.slice(0, limit);
    return {
      entries: page.map(row => row.directory ? { path: row.entry, type: "directory", modifiedAt: new Date(row.updated_at).toISOString() } : metadata(row)),
      nextCursor: rows.length > limit ? Buffer.from(JSON.stringify({ scope: scopeValues(scope), prefix, after: page.at(-1)!.entry })).toString("base64url") : null,
    };
  },
  async transfer(scope: FileScope, rawSource: string, rawDestination: string, move: boolean) {
    const source = location(rawSource), destination = location(rawDestination);
    if (destination === source || destination.startsWith(`${source}/`)) refusal(409, "FILE_PATH_CONFLICT", "Destination cannot be the source or its descendant");
    await locked(scope, async client => {
      const rows = (await client.query<Row>(`SELECT ${fields} FROM ${t("application_files")} WHERE ${where}
        AND (path=$4 OR starts_with(path,$5)) ORDER BY path COLLATE "C"`, [...scopeValues(scope), source, `${source}/`])).rows;
      if (!rows.length) refusal(404, "FILE_NOT_FOUND", "Source not found");
      const existing = await client.query(`SELECT 1 FROM ${t("application_files")} WHERE ${where}
        AND (path=$4 OR starts_with(path,$5)) LIMIT 1`, [...scopeValues(scope), destination, `${destination}/`]);
      if (existing.rowCount) refusal(409, "FILE_PATH_CONFLICT", "Destination already exists");
      await noPathCollision(client, scope, destination);
      if (!move) await account(client, scope, rows.reduce((sum, row) => sum + Number(row.size), 0));
      for (const row of rows) {
        const next = pathValue(destination + row.path.slice(source.length));
        await client.query(`INSERT INTO ${t("application_files")} (domain_id,app_id,owner_id,path,revision,mime,size,bytes)
          SELECT domain_id,app_id,owner_id,$5,$6,mime,size,bytes FROM ${t("application_files")}
          WHERE ${where} AND path=$4`, [...scopeValues(scope), row.path, next, randomUUID()]);
      }
      if (move) await client.query(`DELETE FROM ${t("application_files")} WHERE ${where} AND (path=$4 OR starts_with(path,$5))`, [...scopeValues(scope), source, `${source}/`]);
    });
  },
  async remove(scope: FileScope, rawPath: string, recursive: boolean, revision?: string) {
    const path = location(rawPath);
    await locked(scope, async client => {
      const rows = (await client.query<Row>(`SELECT ${fields} FROM ${t("application_files")} WHERE ${where}
        AND (path=$4 OR starts_with(path,$5))`, [...scopeValues(scope), path, `${path}/`])).rows;
      if (!rows.length) refusal(404, "FILE_NOT_FOUND", "File or directory not found");
      if (revision && (rows.length !== 1 || rows[0].path !== path || rows[0].revision !== revision)) refusal(412, "FILE_REVISION_CONFLICT", "The file changed before deletion");
      if (!recursive && rows.some(row => row.path !== path)) refusal(409, "DIRECTORY_NOT_EMPTY", "Recursive deletion must be explicit");
      await client.query(`DELETE FROM ${t("application_files")} WHERE ${where} AND (path=$4 OR starts_with(path,$5))`, [...scopeValues(scope), path, `${path}/`]);
      await account(client, scope, -rows.reduce((sum, row) => sum + Number(row.size), 0));
    });
  },
  async openAccess(scope: FileScope, prefix: string) {
    applicationFilePrefixSchema.parse(prefix);
    return locked(scope, async client => {
      await client.query(`DELETE FROM ${t("application_file_access")} WHERE expires_at <= now()`);
      const count = Number((await client.query(`SELECT count(*) AS count FROM ${t("application_file_access")} WHERE ${where}`, scopeValues(scope))).rows[0].count);
      if (count >= 64) refusal(429, "FILE_ACCESS_LIMIT", "Close an existing resource access before opening another");
      const id = randomUUID(), token = randomBytes(32).toString("base64url");
      const row = (await client.query(`INSERT INTO ${t("application_file_access")}
        (domain_id,app_id,owner_id,id,token_hash,prefix,expires_at) VALUES($1,$2,$3,$4,$5,$6,now()+make_interval(secs=>$7))
        RETURNING expires_at`, [...scopeValues(scope), id, digest(token), prefix, APPLICATION_FILE_RESOURCE_TTL_SECONDS])).rows[0];
      return { id, token, expiresAt: new Date(row.expires_at).toISOString() };
    });
  },
  async revokeAccess(scope: FileScope, id: string) {
    await db().query(`DELETE FROM ${t("application_file_access")} WHERE ${where} AND id=$4`, [...scopeValues(scope), id]);
  },
  async resource(token: string, relative: string) {
    pathValue(relative);
    const row = (await db().query<{ domain_id: string; app_id: string; owner_id: string; prefix: string }>(
      `SELECT domain_id,app_id,owner_id,prefix FROM ${t("application_file_access")} WHERE token_hash=$1 AND expires_at>now()`, [digest(token)])).rows[0];
    if (!row) refusal(403, "FILE_ACCESS_EXPIRED", "Resource access expired or was revoked");
    if (!relative.startsWith(row.prefix)) refusal(403, "FILE_FORBIDDEN", "Resource is outside the authorized directory");
    return this.read({ domainId: row.domain_id, appId: row.app_id, userId: row.owner_id }, relative);
  },
};
