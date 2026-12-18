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
}

const db = () => getPostgresPool();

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
    const { rows } = await db().query<{ personal_boards: unknown }>(
      `SELECT personal_boards FROM ${table("platform_home_preferences")} WHERE domain_id=$1 AND user_id=$2`,
      [owner.domainId, owner.userId],
    );
    return rows.length ? personalBoardPreferencesSchema.parse(rows[0].personal_boards) : { panelIds: [], selectedPanelId: null };
  },
  async changePersonalBoards(
    owner: PlatformHomeOwner, change: (current: PersonalBoardPreferences) => PersonalBoardPreferences | Promise<PersonalBoardPreferences>,
  ): Promise<PersonalBoardPreferences> {
    return transaction(async client => {
      const preferences = table("platform_home_preferences");
      const key = [owner.domainId, owner.userId];
      await client.query(`INSERT INTO ${preferences} (domain_id,user_id) VALUES ($1,$2) ON CONFLICT DO NOTHING`, key);
      const { rows } = await client.query<{ personal_boards: unknown }>(
        `SELECT personal_boards FROM ${preferences} WHERE domain_id=$1 AND user_id=$2 FOR UPDATE`, key);
      const current = personalBoardPreferencesSchema.parse(rows[0].personal_boards);
      const update = await change(current);
      if (update === current) return current;
      const next = personalBoardPreferencesSchema.parse(update);
      await client.query(`UPDATE ${preferences} SET personal_boards=$3::jsonb WHERE domain_id=$1 AND user_id=$2`,
        [...key, JSON.stringify(next)]);
      return next;
    });
  },
  /** Missing preferences are an empty selection; only a first save creates the row. */
  async preferences(
    owner: PlatformHomeOwner,
  ): Promise<Pick<HomeState, "favorites">> {
    const result = await db().query(
      `SELECT favorites FROM ${table("platform_home_preferences")} WHERE domain_id=$1 AND user_id=$2`,
      [owner.domainId, owner.userId],
    );
    if (!result.rowCount) return { favorites: [] };
    return {
      favorites: homeFavoritesSchema.shape.items.parse(result.rows[0].favorites),
    };
  },
  async saveFavorites(
    owner: PlatformHomeOwner,
    favorites: HomeState["favorites"],
  ): Promise<void> {
    await db().query(
      `INSERT INTO ${table("platform_home_preferences")} (domain_id, user_id, favorites)
       VALUES ($1, $2, $3::jsonb)
       ON CONFLICT (domain_id, user_id) DO UPDATE SET favorites=EXCLUDED.favorites`,
      [owner.domainId, owner.userId, JSON.stringify(favorites)],
    );
  },
  async pinnedObjects(
    owner: PlatformHomeOwner,
  ): Promise<HomePinnedObject[]> {
    const result = await db().query<{ pinned_objects: unknown }>(
      `SELECT pinned_objects FROM ${table("platform_home_preferences")} WHERE domain_id=$1 AND user_id=$2`,
      [owner.domainId, owner.userId],
    );
    if (!result.rowCount) return [];
    return homePinnedObjectsSchema.shape.items.parse(result.rows[0].pinned_objects ?? []);
  },
  async savePinnedObjects(
    owner: PlatformHomeOwner,
    pinnedObjects: HomePinnedObject[],
  ): Promise<void> {
    const validated = homePinnedObjectsSchema.shape.items.parse(pinnedObjects);
    await db().query(
      `INSERT INTO ${table("platform_home_preferences")} (domain_id, user_id, pinned_objects)
       VALUES ($1, $2, $3::jsonb)
       ON CONFLICT (domain_id, user_id) DO UPDATE SET pinned_objects=EXCLUDED.pinned_objects`,
      [owner.domainId, owner.userId, JSON.stringify(validated)],
    );
  },
  async pinnedSessions(
    owner: PlatformHomeOwner,
  ): Promise<string[]> {
    const result = await db().query<{ pinned_sessions: unknown }>(
      `SELECT pinned_sessions FROM ${table("platform_home_preferences")} WHERE domain_id=$1 AND user_id=$2`,
      [owner.domainId, owner.userId],
    );
    if (!result.rowCount) return [];
    return homePinnedSessionsSchema.parse(result.rows[0].pinned_sessions ?? []);
  },
  async savePinnedSessions(
    owner: PlatformHomeOwner,
    pinnedSessions: string[],
  ): Promise<void> {
    const validated = homePinnedSessionsSchema.parse(pinnedSessions);
    await db().query(
      `INSERT INTO ${table("platform_home_preferences")} (domain_id, user_id, pinned_sessions)
       VALUES ($1, $2, $3::jsonb)
       ON CONFLICT (domain_id, user_id) DO UPDATE SET pinned_sessions=EXCLUDED.pinned_sessions`,
      [owner.domainId, owner.userId, JSON.stringify(validated)],
    );
  },
  async allFavoriteState(owner: PlatformHomeOwner): Promise<{
    favorites: HomeState["favorites"];
    pinnedSessions: string[];
    pinnedObjects: HomePinnedObject[];
  }> {
    const result = await db().query<{
      favorites: unknown;
      pinned_sessions: unknown;
      pinned_objects: unknown;
    }>(
      `SELECT favorites, pinned_sessions, pinned_objects
       FROM ${table("platform_home_preferences")} WHERE domain_id=$1 AND user_id=$2`,
      [owner.domainId, owner.userId],
    );
    if (!result.rowCount) {
      return { favorites: [], pinnedSessions: [], pinnedObjects: [] };
    }
    const row = result.rows[0]!;
    return {
      favorites: homeFavoritesSchema.shape.items.parse(row.favorites ?? []),
      pinnedSessions: homePinnedSessionsSchema.parse(row.pinned_sessions ?? []),
      pinnedObjects: homePinnedObjectsSchema.shape.items.parse(row.pinned_objects ?? []),
    };
  },
  async recentApplications(
    owner: PlatformHomeOwner,
  ): Promise<HomeState["recentApplications"]> {
    const result = await db().query(
      `SELECT application_id AS "applicationId", last_opened_at AS "lastOpenedAt"
       FROM ${table("platform_application_usage")}
       WHERE domain_id=$1 AND user_id=$2
       ORDER BY last_opened_at DESC, application_id`,
      [owner.domainId, owner.userId],
    );
    return result.rows.map(usageRow);
  },
  async recordApplicationOpen(
    owner: PlatformHomeOwner,
    applicationId: string,
  ): Promise<HomeState["recentApplications"][number]> {
    const result = await db().query(
      `INSERT INTO ${table("platform_application_usage")} (domain_id, user_id, application_id, last_opened_at)
       VALUES ($1, $2, $3, now())
       ON CONFLICT (domain_id, user_id, application_id) DO UPDATE SET last_opened_at=EXCLUDED.last_opened_at
       RETURNING application_id AS "applicationId", last_opened_at AS "lastOpenedAt"`,
      [owner.domainId, owner.userId, applicationId],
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

export async function deleteDomainMemberHomeData(domainId: string, userId: string): Promise<void> {
  await transaction(async client => {
    const key = [domainId, userId];
    await client.query(`DELETE FROM ${table("platform_home_preferences")} WHERE domain_id=$1 AND user_id=$2`, key);
    await client.query(`DELETE FROM ${table("platform_application_usage")} WHERE domain_id=$1 AND user_id=$2`, key);
  });
}
