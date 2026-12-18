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
import { transaction } from "../../infrastructure/postgres-transaction";

export interface PlatformHomeOwner {
  domainId: string;
  userId: string;
  membershipId?: string;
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

function staleMembership(owner: PlatformHomeOwner, membershipId: string | null) {
  return owner.membershipId !== undefined && membershipId !== null && membershipId !== owner.membershipId;
}

async function readPreferences<Column extends PreferenceColumn>(owner: PlatformHomeOwner, columns: readonly Column[]) {
  const { rows: [row] } = await db().query<Record<Column, unknown> & { membership_id: string | null }>(
    `SELECT membership_id, ${columns.join(", ")} FROM ${table("platform_home_preferences")} WHERE domain_id=$1 AND user_id=$2`,
    [owner.domainId, owner.userId],
  );
  return row && !staleMembership(owner, row.membership_id) ? row : undefined;
}

async function savePreference(
  owner: PlatformHomeOwner, column: "favorites" | "pinned_objects" | "pinned_sessions", value: unknown,
) {
  const storedMembership = "stored.membership_id";
  const stale = `EXCLUDED.membership_id IS NOT NULL AND ${storedMembership} IS NOT NULL
         AND ${storedMembership} <> EXCLUDED.membership_id`;
  const preserveOrReset = Object.entries(preferenceDefaults)
    .filter(([other]) => other !== column)
    .map(([other, empty]) => `${other}=CASE WHEN ${stale} THEN ${empty} ELSE stored.${other} END`);
  await db().query(
    `INSERT INTO ${table("platform_home_preferences")} AS stored (domain_id, user_id, membership_id, ${column})
     VALUES ($1, $2, $3, $4::jsonb)
     ON CONFLICT (domain_id, user_id) DO UPDATE SET
       ${column}=EXCLUDED.${column},
       ${preserveOrReset.join(", ")},
       membership_id=COALESCE(EXCLUDED.membership_id, ${storedMembership})`,
    [owner.domainId, owner.userId, owner.membershipId ?? null, JSON.stringify(value)],
  );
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
    return transaction(async client => {
      const preferences = table("platform_home_preferences");
      const key = [owner.domainId, owner.userId];
      const membershipId = owner.membershipId ?? null;
      await client.query(
        `INSERT INTO ${preferences} (domain_id,user_id,membership_id) VALUES ($1,$2,$3) ON CONFLICT DO NOTHING`,
        [...key, membershipId],
      );
      const { rows: [row] } = await client.query<{ membership_id: string | null; personal_boards: unknown }>(
        `SELECT membership_id, personal_boards FROM ${preferences} WHERE domain_id=$1 AND user_id=$2 FOR UPDATE`, key);
      const stale = staleMembership(owner, row.membership_id);
      if (stale) {
        await client.query(
          `UPDATE ${preferences} SET personal_boards=DEFAULT, favorites=DEFAULT, pinned_objects=DEFAULT,
             pinned_sessions=DEFAULT, home_panel_id=NULL, membership_id=$3 WHERE domain_id=$1 AND user_id=$2`,
          [...key, membershipId],
        );
      }
      const current = stale ? emptyBoards() : personalBoardPreferencesSchema.parse(row.personal_boards);
      const update = await change(current);
      const next = update === current ? current : personalBoardPreferencesSchema.parse(update);
      if (update !== current || (membershipId !== null && row.membership_id === null)) {
        await client.query(
          `UPDATE ${preferences} SET personal_boards=$3::jsonb, membership_id=COALESCE($4,membership_id)
           WHERE domain_id=$1 AND user_id=$2`,
          [...key, JSON.stringify(next), membershipId],
        );
      }
      return next;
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
       WHERE domain_id=$1 AND user_id=$2${owner.membershipId !== undefined ? " AND (membership_id IS NULL OR membership_id=$3)" : ""}
       ORDER BY last_opened_at DESC, application_id`,
      [owner.domainId, owner.userId, ...(owner.membershipId !== undefined ? [owner.membershipId] : [])],
    );
    return result.rows.map(usageRow);
  },
  async recordApplicationOpen(
    owner: PlatformHomeOwner,
    applicationId: string,
  ): Promise<HomeState["recentApplications"][number]> {
    const result = await db().query(
      `INSERT INTO ${table("platform_application_usage")} AS stored (domain_id, user_id, application_id, last_opened_at, membership_id)
       VALUES ($1, $2, $3, now(), $4)
       ON CONFLICT (domain_id, user_id, application_id) DO UPDATE SET
         last_opened_at=EXCLUDED.last_opened_at, membership_id=COALESCE(EXCLUDED.membership_id, stored.membership_id)
       RETURNING application_id AS "applicationId", last_opened_at AS "lastOpenedAt"`,
      [owner.domainId, owner.userId, applicationId, owner.membershipId ?? null],
    );
    return usageRow(result.rows[0]);
  },
};

/** A deleted global account loses its home data in every domain. */
export async function deleteUserHomeData(userId: string): Promise<void> {
  await transaction(async (client) => {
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

export async function deleteDomainMemberHomeData(domainId: string, userId: string, membershipId: string): Promise<void> {
  await transaction(async client => {
    const key = [domainId, userId, membershipId];
    const where = "domain_id=$1 AND user_id=$2 AND (membership_id IS NULL OR membership_id=$3)";
    await client.query(`DELETE FROM ${table("platform_home_preferences")} WHERE ${where}`, key);
    await client.query(`DELETE FROM ${table("platform_application_usage")} WHERE ${where}`, key);
  });
}
