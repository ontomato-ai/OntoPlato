import {
  homeFavoritesSchema,
  homePinnedObjectsSchema,
  homePinnedSessionsSchema,
  personalBoardPreferencesSchema,
  type PersonalBoardPreferences,
  type HomePinnedObject,
  type HomeState,
} from "@ontomato/contracts/platform-home";
import {
  getPostgresPool,
  qualifiedTable as table,
} from "../../infrastructure/postgres";
import type { PoolClient } from "pg";
import { HttpError } from "../../utils/errors";
import { transaction } from "../../infrastructure/postgres-transaction";

export interface PlatformHomeOwner {
  domainId: string;
  userId: string;
  membershipId?: string;
  membershipSeq?: number;
}

const db = () => getPostgresPool();

const emptyBoards = (): PersonalBoardPreferences => ({ panelIds: [], selectedPanelId: null });
const preferenceDefaults = {
  personal_boards: `'${JSON.stringify(emptyBoards())}'::jsonb`,
  favorites: "'[]'::jsonb",
  pinned_objects: "'[]'::jsonb",
  pinned_sessions: "'[]'::jsonb",
  home_panel_id: "NULL",
};

type PreferenceColumn = keyof typeof preferenceDefaults;

const ownerKey = (owner: PlatformHomeOwner) => [owner.domainId, owner.userId];
const membershipKey = (owner: PlatformHomeOwner) => [...ownerKey(owner), owner.membershipId ?? null, owner.membershipSeq ?? null];
const removedMembership = () => `SELECT 1 FROM ${table("platform_home_removed_memberships")}
  WHERE domain_id=$1 AND user_id=$2 AND removed_seq >= $4::bigint`;
const membershipMatches = `CASE WHEN $4::bigint IS NOT NULL AND membership_seq IS NOT NULL
  THEN membership_seq=$4 ELSE ($3::text IS NULL OR membership_id IS NULL OR membership_id=$3) END`;

function staleMembershipError() {
  return new HttpError(403, "Domain membership is no longer active", "DOMAIN_MEMBER_REQUIRED");
}

// Serialize writes and removals for this member, including when no Home rows exist yet.
async function lockMembership(client: PoolClient, domainId: string, userId: string) {
  await client.query("SELECT pg_advisory_xact_lock(hashtextextended($1,0))", [JSON.stringify(["platform-home", domainId, userId])]);
}

async function withHomeWrite<T>(owner: PlatformHomeOwner, write: (client: PoolClient) => Promise<T>) {
  if (owner.membershipSeq === undefined || !Number.isInteger(owner.membershipSeq) || owner.membershipSeq < 1) {
    throw staleMembershipError();
  }
  return transaction(async client => {
    await lockMembership(client, owner.domainId, owner.userId);
    const { rows: [row] } = await client.query<{ stale: boolean }>(
      `SELECT EXISTS (
        SELECT 1 FROM ${table("platform_home_removed_memberships")} WHERE domain_id=$1 AND user_id=$2 AND removed_seq >= $3
        UNION ALL
        SELECT 1 FROM ${table("platform_home_preferences")} WHERE domain_id=$1 AND user_id=$2 AND membership_seq > $3
        UNION ALL
        SELECT 1 FROM ${table("platform_application_usage")} WHERE domain_id=$1 AND user_id=$2 AND membership_seq > $3
      ) AS stale`,
      [...ownerKey(owner), owner.membershipSeq],
    );
    if (row.stale) throw staleMembershipError();
    return write(client);
  });
}

async function readPreferences<Column extends PreferenceColumn>(owner: PlatformHomeOwner, columns: readonly Column[]) {
  const { rows: [row] } = await db().query<Record<Column, unknown>>(
    `SELECT ${columns.join(", ")} FROM ${table("platform_home_preferences")}
     WHERE domain_id=$1 AND user_id=$2 AND ${membershipMatches} AND NOT EXISTS (${removedMembership()})`,
    membershipKey(owner),
  );
  return row;
}

async function changePreference<T>(
  owner: PlatformHomeOwner, column: Exclude<PreferenceColumn, "home_panel_id">,
  change: (current: unknown) => Promise<{ value: T; changed: boolean }> | { value: T; changed: boolean },
): Promise<T> {
  return withHomeWrite(owner, async client => {
    const preferences = table("platform_home_preferences");
    const key = membershipKey(owner);
    await client.query(
      `INSERT INTO ${preferences} (domain_id, user_id, membership_id, membership_seq) VALUES ($1, $2, $3, $4)
       ON CONFLICT DO NOTHING`, key,
    );
    const { rows: [row] } = await client.query<{ value: unknown; matches: boolean; needs_stamp: boolean }>(
      `SELECT ${column} AS value, ${membershipMatches} AS matches,
         (membership_id IS NULL AND $3::text IS NOT NULL OR membership_seq IS NULL AND $4::bigint IS NOT NULL) AS needs_stamp
       FROM ${preferences} WHERE domain_id=$1 AND user_id=$2 FOR UPDATE`, key,
    );
    const { value, changed } = await change(row.matches ? row.value : undefined);
    if (changed || !row.matches || row.needs_stamp) {
      const reset = row.matches ? [] : Object.entries(preferenceDefaults)
        .filter(([other]) => other !== column)
        .map(([other, empty]) => `${other}=${empty}`);
      await client.query(
        `UPDATE ${preferences} SET ${[
          `${column}=$5::jsonb`, "membership_id=COALESCE($3,membership_id)", "membership_seq=COALESCE($4,membership_seq)", ...reset,
        ].join(", ")} WHERE domain_id=$1 AND user_id=$2`,
        [...key, JSON.stringify(value)],
      );
    }
    return value;
  });
}

async function savePreference(
  owner: PlatformHomeOwner, column: "favorites" | "pinned_objects" | "pinned_sessions", value: unknown,
) {
  await changePreference(owner, column, () => ({ value, changed: true }));
}

function usageRow(row: {
  applicationId: string;
  lastOpenedAt: Date;
}): HomeState["recentApplications"][number] {
  return {
    applicationId: row.applicationId,
    lastOpenedAt: row.lastOpenedAt.toISOString(),
  };
}

export const platformHomeStore = {
  async personalBoards(owner: PlatformHomeOwner): Promise<PersonalBoardPreferences> {
    const row = await readPreferences(owner, ["personal_boards"]);
    return row ? personalBoardPreferencesSchema.parse(row.personal_boards) : emptyBoards();
  },
  async changePersonalBoards(
    owner: PlatformHomeOwner, change: (current: PersonalBoardPreferences) => PersonalBoardPreferences | Promise<PersonalBoardPreferences>,
  ): Promise<PersonalBoardPreferences> {
    return changePreference(owner, "personal_boards", async value => {
      const current = value === undefined ? emptyBoards() : personalBoardPreferencesSchema.parse(value);
      const update = await change(current);
      const changed = update !== current;
      return { value: changed ? personalBoardPreferencesSchema.parse(update) : current, changed };
    });
  },
  /** Missing preferences are an empty selection; only a first save creates the row. */
  async preferences(owner: PlatformHomeOwner): Promise<Pick<HomeState, "favorites">> {
    const row = await readPreferences(owner, ["favorites"]);
    return { favorites: row ? homeFavoritesSchema.shape.items.parse(row.favorites) : [] };
  },
  async saveFavorites(owner: PlatformHomeOwner, favorites: HomeState["favorites"]): Promise<void> {
    await savePreference(owner, "favorites", favorites);
  },
  async pinnedObjects(owner: PlatformHomeOwner): Promise<HomePinnedObject[]> {
    const row = await readPreferences(owner, ["pinned_objects"]);
    return homePinnedObjectsSchema.shape.items.parse(row?.pinned_objects ?? []);
  },
  async savePinnedObjects(owner: PlatformHomeOwner, pinnedObjects: HomePinnedObject[]): Promise<void> {
    await savePreference(owner, "pinned_objects", homePinnedObjectsSchema.shape.items.parse(pinnedObjects));
  },
  async pinnedSessions(owner: PlatformHomeOwner): Promise<string[]> {
    const row = await readPreferences(owner, ["pinned_sessions"]);
    return homePinnedSessionsSchema.parse(row?.pinned_sessions ?? []);
  },
  async savePinnedSessions(owner: PlatformHomeOwner, pinnedSessions: string[]): Promise<void> {
    await savePreference(owner, "pinned_sessions", homePinnedSessionsSchema.parse(pinnedSessions));
  },
  async allFavoriteState(owner: PlatformHomeOwner): Promise<{
    favorites: HomeState["favorites"];
    pinnedSessions: string[];
    pinnedObjects: HomePinnedObject[];
  }> {
    const row = await readPreferences(owner, ["favorites", "pinned_sessions", "pinned_objects"]);
    return {
      favorites: homeFavoritesSchema.shape.items.parse(row?.favorites ?? []),
      pinnedSessions: homePinnedSessionsSchema.parse(row?.pinned_sessions ?? []),
      pinnedObjects: homePinnedObjectsSchema.shape.items.parse(row?.pinned_objects ?? []),
    };
  },
  async recentApplications(
    owner: PlatformHomeOwner,
  ): Promise<HomeState["recentApplications"]> {
    const result = await db().query(
      `SELECT application_id AS "applicationId", last_opened_at AS "lastOpenedAt"
       FROM ${table("platform_application_usage")}
       WHERE domain_id=$1 AND user_id=$2 AND ${membershipMatches} AND NOT EXISTS (${removedMembership()})
       ORDER BY last_opened_at DESC, application_id`,
      membershipKey(owner),
    );
    return result.rows.map(usageRow);
  },
  async recordApplicationOpen(
    owner: PlatformHomeOwner,
    applicationId: string,
  ): Promise<HomeState["recentApplications"][number]> {
    return withHomeWrite(owner, async client => {
      const result = await client.query(
        `INSERT INTO ${table("platform_application_usage")} AS stored
           (domain_id, user_id, membership_id, membership_seq, application_id, last_opened_at)
         VALUES ($1, $2, $3, $4, $5, now())
         ON CONFLICT (domain_id, user_id, application_id) DO UPDATE SET
           last_opened_at=EXCLUDED.last_opened_at,
           membership_id=COALESCE(EXCLUDED.membership_id, stored.membership_id),
           membership_seq=COALESCE(EXCLUDED.membership_seq, stored.membership_seq)
         RETURNING application_id AS "applicationId", last_opened_at AS "lastOpenedAt"`,
        [...membershipKey(owner), applicationId],
      );
      return usageRow(result.rows[0]);
    });
  },
};

/** A deleted global account loses its home data in every domain. */
export async function deleteUserHomeData(userId: string): Promise<void> {
  await transaction(async (client) => {
    await client.query(`DELETE FROM ${table("platform_home_removed_memberships")} WHERE user_id=$1`, [userId]);
    await client.query(
      `DELETE FROM ${table("platform_home_preferences")} WHERE user_id=$1`,
      [userId],
    );
    await client.query(
      `DELETE FROM ${table("platform_application_usage")} WHERE user_id=$1`,
      [userId],
    );
  });
}

export async function deleteDomainMemberHomeData(
  domainId: string, userId: string, membershipId: string, membershipSeq?: number,
): Promise<void> {
  await transaction(async client => {
    await lockMembership(client, domainId, userId);
    const key = [domainId, userId];
    if (membershipSeq !== undefined) {
      await client.query(
        `INSERT INTO ${table("platform_home_removed_memberships")} AS stored (domain_id, user_id, removed_seq)
         VALUES ($1, $2, $3)
         ON CONFLICT (domain_id, user_id) DO UPDATE SET removed_seq=GREATEST(stored.removed_seq, EXCLUDED.removed_seq)`,
        [...key, membershipSeq],
      );
    }
    const where = membershipSeq === undefined
      ? "domain_id=$1 AND user_id=$2 AND (membership_id IS NULL OR membership_id=$3)"
      : `domain_id=$1 AND user_id=$2 AND ((membership_seq IS NOT NULL AND membership_seq <= $3)
        OR (membership_seq IS NULL AND (membership_id IS NULL OR membership_id=$4)))`;
    const values = membershipSeq === undefined ? [...key, membershipId] : [...key, membershipSeq, membershipId];
    await client.query(`DELETE FROM ${table("platform_home_preferences")} WHERE ${where}`, values);
    await client.query(`DELETE FROM ${table("platform_application_usage")} WHERE ${where}`, values);
  });
}
