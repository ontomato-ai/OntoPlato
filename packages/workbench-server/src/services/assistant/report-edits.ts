import { isReportArtifactPath } from "@ontomato/contracts/agent-artifact-markdown";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";
import { getPostgresPool, qualifiedTable } from "../../infrastructure/postgres";
import { HttpError } from "../../utils/errors";

const edits = () => qualifiedTable("assistant_report_edits");

export async function readReportEdit(artifact: RuntimeArtifact) {
  if (!isReportArtifactPath(artifact.path)) return undefined;
  const { rows } = await getPostgresPool().query<{ revision: number; markdown: Buffer }>(
    `SELECT revision, markdown FROM ${edits()} WHERE session_id=$1 AND artifact_id=$2`,
    [artifact.sessionId, artifact.id],
  );
  return rows[0];
}

export async function writeReportEdit(artifact: RuntimeArtifact, revision: number, bytes: Buffer) {
  const params = [artifact.sessionId, artifact.id, bytes, revision];
  const pool = getPostgresPool();
  // A new draft can only be created at revision zero. Updates compare their base revision atomically.
  const write = revision === 0
    ? `INSERT INTO ${edits()} (session_id,artifact_id,markdown,revision)
       SELECT $1,$2,$3,$4+1 ON CONFLICT (session_id,artifact_id) DO NOTHING RETURNING revision`
    : `UPDATE ${edits()} SET markdown=$3,revision=revision+1,updated_at=now()
       WHERE session_id=$1 AND artifact_id=$2 AND revision=$4 RETURNING revision`;
  const { rows } = await pool.query<{ revision: number }>(write, params);
  if (rows[0]) return rows[0];
  const current = await readReportEdit(artifact);
  if (current?.markdown.equals(bytes)) return { revision: current.revision };
  throw new HttpError(409, "The report was changed. Reopen it before saving.", "REPORT_EDIT_CONFLICT");
}
