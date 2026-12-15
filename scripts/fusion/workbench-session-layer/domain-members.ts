import { createHmac, timingSafeEqual } from "node:crypto";
import pg from "pg";
import { Router } from "express";
import { HttpError } from "../../utils/errors";
import { wrap } from "../utils/agent-host";

/**
 * Domain membership, read by the governance backend.
 *
 * The platform owns membership; the governance service needs it to answer "is this
 * reader still a member of the domain?" on every session exchange, so that leaving
 * a domain actually revokes access instead of only stopping future provisioning.
 *
 * The endpoint is machine-to-machine only: callers sign `domainId.timestamp` with
 * the same assertion secret the platform uses in the other direction, and requests
 * outside the clock skew are refused.
 */
const SKEW_SECONDS = 120;
const MAX_MEMBERS = 5_000;

let pool: pg.Pool | null = null;

function enginePool(): pg.Pool {
  if (!pool) {
    const connectionString = (process.env.DATA_ENGINE_DATABASE_URL || "").trim();
    if (!connectionString) throw new HttpError(503, "Domain membership store is not configured", "MEMBERSHIP_UNCONFIGURED");
    pool = new pg.Pool({ connectionString, max: 4, idleTimeoutMillis: 30_000 });
  }
  return pool;
}

function assertionSecret(): string {
  const secret = (process.env.DATAGOV_ASSERTION_SECRET || "").trim();
  if (!secret) throw new HttpError(503, "Domain membership endpoint is not configured", "MEMBERSHIP_UNCONFIGURED");
  return secret;
}

function verify(domainId: string, timestamp: string | undefined, signature: string | undefined): void {
  const seconds = Number(timestamp);
  if (!Number.isFinite(seconds) || Math.abs(Date.now() / 1000 - seconds) > SKEW_SECONDS)
    throw new HttpError(401, "Membership assertion expired");
  const expected = createHmac("sha256", assertionSecret()).update(`${domainId}.${seconds}`).digest("hex");
  const provided = Buffer.from(String(signature || ""), "utf8");
  const wanted = Buffer.from(expected, "utf8");
  if (provided.length !== wanted.length || !timingSafeEqual(provided, wanted))
    throw new HttpError(401, "Membership assertion is invalid");
}

export type DomainMember = { userId: string; userName: string | null; loginCode: string | null; active: boolean };

export async function listDomainMembers(domainId: string): Promise<DomainMember[]> {
  const result = await enginePool().query<{ id: string; user_name: string | null; login_code: string | null; active: number | boolean }>(
    `SELECT u.id, u.user_name, u.login_code, u.active
       FROM sys_domain_membership m
       JOIN sys_user u ON u.id = m.user_id
      WHERE m.domain_id = $1
      ORDER BY u.user_name NULLS LAST, u.id
      LIMIT $2`,
    [domainId, MAX_MEMBERS],
  );
  return result.rows.map(row => ({
    userId: String(row.id),
    userName: row.user_name,
    loginCode: row.login_code,
    active: row.active === true || row.active === 1,
  }));
}

export function createDomainMembersRouter() {
  const router = Router();
  router.get("/:domainId", wrap(async (req, res) => {
    const domainId = String(req.params.domainId || "");
    if (!/^[1-9]\d{0,18}$/.test(domainId)) throw new HttpError(400, "Invalid domain");
    verify(domainId, req.header("x-platform-timestamp"), req.header("x-platform-signature"));
    res.set("Cache-Control", "no-store").json({ members: await listDomainMembers(domainId) });
  }));
  return router;
}
