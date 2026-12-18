import { withScheduledUserActivity } from "../assistant/scheduled-activity";
import { deleteUserState } from "../assistant/user-state";
import { createLogger } from "../../logging/logger";
import { deleteUserAssistantSessions } from "../assistant/cleanup";
import { getPostgresPool, qualifiedTable } from "../../infrastructure/postgres";
import { deleteDomainMemberHomeData, deleteUserHomeData } from "../platform-home/store";

async function deleteUserDashboards(userId: string, domainId?: string) {
  const pool = getPostgresPool();
  const table = qualifiedTable("dashboards");
  const { rows } = await pool.query<{ present: boolean }>("SELECT to_regclass($1) IS NOT NULL AS present", [table]);
  if (!rows[0].present) return;
  if (domainId === undefined) {
    await pool.query(`DELETE FROM ${table} WHERE owner_id=$1 AND domain_id <> ''`, [userId]);
  } else {
    await pool.query(`DELETE FROM ${table} WHERE owner_id=$1 AND domain_id=$2`, [userId, domainId]);
  }
}

const logger = createLogger("user-resource-cleanup");
const stages: [string, (userId: string) => Promise<void>][] = [
  ["assistant conversations", deleteUserAssistantSessions],
  ["dashboards", deleteUserDashboards],
  ["home preferences and application usage", deleteUserHomeData],
  ["memory and preferences", deleteUserState],
];

/** Complete cleanup of a deleted global account; any failed stage leaves its event unacknowledged. */
export async function cleanupDeletedUsers(
  userIds: readonly string[],
): Promise<void> {
  for (const userId of new Set(userIds)) {
    await withScheduledUserActivity(userId, async () => {
    for (const [stage, cleanup] of stages) {
      try {
        await cleanup(userId);
      } catch (error) {
        logger.error(
          `Failed to clean up deleted account resources userId=${userId} stage=${stage}`,
          error instanceof Error ? error : new Error(String(error)),
        );
        throw error;
      }
    }
    });
  }
}

export async function cleanupRemovedDomainMember(domainId: string, userId: string, membershipId: string, membershipSeq?: number): Promise<void> {
  await deleteDomainMemberHomeData(domainId, userId, membershipId, membershipSeq);
  await deleteUserDashboards(userId, domainId);
}
