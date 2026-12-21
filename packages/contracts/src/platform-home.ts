import { z } from "zod";
import { runtimeIdSchema, runtimeRelativePathSchema, runtimeTimestampSchema } from "./agent-runtime-values";
import { productNameSchema } from "./product-catalogue-values";
import { panelDefinitionContentSchema, productProjectionInputSchema } from "./product-panels";
import { domainProductIdSchema } from "./product-record-id";

/**
 * The platform home's personal state: what a user pinned, when they last opened each application, and their latest conversations. These are references only; names, entries and access always come from the
 * application catalog and the agent list, and a reference the reader can no longer open is simply not shown.
 */
export const homeItemRefSchema = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("application"), id: z.string().min(1) }).strict(),
  z.object({ kind: z.literal("agent"), id: runtimeIdSchema }).strict(),
]);
export type HomeItemRef = z.infer<typeof homeItemRefSchema>;

const distinct = <T>(key: (item: T) => string) => (items: T[]) => new Set(items.map(key)).size === items.length;

/** The pinned items in the user's order; the array position is the order. */
export const homeFavoritesSchema = z
  .object({ items: z.array(homeItemRefSchema).refine(distinct((item) => `${item.kind}:${item.id}`), "duplicate item") })
  .strict();
export type HomeFavorites = z.infer<typeof homeFavoritesSchema>;

/** Ordered pinned conversation session IDs (max 20); session titles belong to platform:AgentSession. */
export const homePinnedSessionsSchema = z
  .array(runtimeIdSchema)
  .max(20)
  .refine(distinct((id) => id), "duplicate pinned session");
export type HomePinnedSessions = z.infer<typeof homePinnedSessionsSchema>;

/** Target filter groups supported by platform:Favorite.list. */
export const favoriteTargetGroupSchema = z.enum([
  "all",
  "apps",
  "applications",
  "agents",
  "sessions",
  "objects",
]);
export type FavoriteTargetGroup = z.infer<typeof favoriteTargetGroupSchema>;

export const favoriteMoveDirectionSchema = z.enum(["up", "down"]);
export type FavoriteMoveDirection = z.infer<typeof favoriteMoveDirectionSchema>;

/** One pinned business object reference shown in the user's favorites, deduplicated by className + primaryKey. Titles always come live from the object owner. */
export const homePinnedObjectSchema = z.object({
  className: z.string().min(1).max(200),
  primaryKey: z.string().min(1).max(1000),
});
export type HomePinnedObject = z.infer<typeof homePinnedObjectSchema>;

export const homePinnedObjectsSchema = z
  .object({
    items: z
      .array(homePinnedObjectSchema)
      .max(30)
      .refine(distinct((item) => JSON.stringify([item.className, item.primaryKey])), "duplicate pinned object"),
  })
  .strict();
export type HomePinnedObjects = z.infer<typeof homePinnedObjectsSchema>;

export const homeStateSchema = z
  .object({
    favorites: homeFavoritesSchema.shape.items,
    /**
     * What the domain shows everyone in the rail, in order, ahead of the reader's own favorites: the defaults its
     * administrators chose, or the product's when they never chose. Like favorites, references only.
     */
    railDefaults: homeFavoritesSchema.shape.items,
    /** One row per application: the last time its entry was opened. */
    recentApplications: z.array(z.object({ applicationId: z.string().min(1), lastOpenedAt: runtimeTimestampSchema }).strict()),
    /**
     * The user's own latest conversations, newest first and at most six: ones they started themselves (scheduled runs do
     * not count) and that have run at least once. The title is empty until the conversation has one.
     */
    recentConversations: z.array(
      z.object({ sessionId: runtimeIdSchema, agentId: runtimeIdSchema, title: z.string(), updatedAt: runtimeTimestampSchema }).strict(),
    ),
  })
  .strict();
export type HomeState = z.infer<typeof homeStateSchema>;

export const homeApplicationOpenedSchema = z
  .object({ applicationId: z.string().min(1), lastOpenedAt: runtimeTimestampSchema })
  .strict();
export type HomeApplicationOpened = z.infer<typeof homeApplicationOpenedSchema>;

/**
 * Personal board shell preferences (`platform_home_preferences.personal_boards`): the caller's tab order and selected tab
 * only. Names, ownership and scope always come from the panels themselves, never from a copy kept here.
 * `PUT /platform/home/boards` accepts only a reordering of the current tabs or a new selection; tabs join or leave the list
 * through the registered personal board operations.
 */
export const PERSONAL_BOARDS_PATH = "/platform/home/boards";
export const personalBoardPreferencesSchema = z.object({
  panelIds: z.array(domainProductIdSchema).max(50).refine(distinct((id) => id), "duplicate board"),
  selectedPanelId: domainProductIdSchema.nullable().optional(),
}).strict().refine(
  (value) => value.selectedPanelId == null || value.panelIds.includes(value.selectedPanelId),
  { message: "The selected board must be one of the boards", path: ["selectedPanelId"] },
);
export type PersonalBoardPreferences = z.infer<typeof personalBoardPreferencesSchema>;

/** The open target of a personal board tab on the home page. */
export function personalBoardPath(panelId: string): string {
  return `/home?board=${encodeURIComponent(panelId)}`;
}

/** A standard board's append area; pins land in one of these groups. */
export const personalBoardGroupSchema = z.object({ id: z.string().min(1).max(200), title: z.string().max(200) }).strict();
export type PersonalBoardGroup = z.infer<typeof personalBoardGroupSchema>;

/**
 * One tab the shell shows, resolved for the caller. The tab title is the panel's own `name`. A `custom` layout is a freely
 * authored panel: pins never insert into it. `available: false` means the referenced panel can no longer be opened by the
 * caller (deleted or no longer readable); the shell offers detach and shows nothing else of it.
 */
export const personalBoardSummarySchema = z.object({
  panelId: domainProductIdSchema,
  name: z.string(),
  description: z.string(),
  scope: z.enum(["personal", "domain"]),
  layoutKind: z.enum(["standard", "custom"]),
  groups: z.array(personalBoardGroupSchema).optional(),
  revision: z.number().int().positive(),
  editable: z.boolean(),
  available: z.boolean(),
}).strict();
export type PersonalBoardSummary = z.infer<typeof personalBoardSummarySchema>;

/** `GET /platform/home/boards` (and the PUT echo): the caller's tabs in order with the selected one. */
export const personalBoardsResponseSchema = z.object({
  boards: z.array(personalBoardSummarySchema),
  selectedPanelId: domainProductIdSchema.nullable(),
}).strict();
export type PersonalBoardsResponse = z.infer<typeof personalBoardsResponseSchema>;

const boardPanelId = domainProductIdSchema;
const boardRevision = z.number().int().positive();

/**
 * `personalBoards.pin` input: a conversation artifact reference only. The server reads the artifact from the caller's own
 * session in the current domain, verifies its kind and evidence, and settles what it needs; no code, hash or query travels
 * here. With no target the pin appends to the selected standard board, or creates a new standard board (named `boardName`
 * when given) when there is none or the selected one is a custom layout.
 */
export const personalBoardPinInputSchema = z.object({
  sessionId: runtimeIdSchema,
  runId: runtimeIdSchema,
  artifactId: runtimeIdSchema.optional(),
  artifactPath: runtimeRelativePathSchema.optional(),
  kind: z.enum(["chart", "dataset", "report"]),
  boardPanelId: boardPanelId.optional(),
  groupId: personalBoardGroupSchema.shape.id.optional(),
  boardName: productNameSchema.optional(),
  title: productNameSchema.optional(),
}).strict().superRefine((input, ctx) => {
  const issue = (path: string, message: string) => ctx.addIssue({ code: z.ZodIssueCode.custom, path: [path], message });
  if ((input.artifactId === undefined) === (input.artifactPath === undefined))
    issue("artifactId", "Give exactly one of artifactId or artifactPath");
  if (input.groupId !== undefined && input.boardPanelId === undefined) issue("groupId", "A group needs its board");
  if (input.boardName !== undefined && input.boardPanelId !== undefined) issue("boardName", "Name a new board or choose an existing one");
});
export type PersonalBoardPinInput = z.infer<typeof personalBoardPinInputSchema>;
/** Where the pin landed; the client opens `personalBoardPath(panelId)`. */
export const personalBoardPinResultSchema = z.object({
  panelId: boardPanelId,
  groupId: personalBoardGroupSchema.shape.id,
  projectionIds: z.array(domainProductIdSchema).min(1),
  createdBoard: z.boolean(),
  /** Report parts that could not become a projection (for example a chart without verifiable metric evidence). */
  skipped: z.number().int().positive().optional(),
}).strict();
export type PersonalBoardPinResult = z.infer<typeof personalBoardPinResultSchema>;

/** `personalBoards.create`: a new empty standard personal board, appended to the tabs and selected. */
export const personalBoardCreateInputSchema = z.object({ name: productNameSchema }).strict();
/** `personalBoards.rename`: changes the panel's `name`, the only tab title. */
export const personalBoardRenameInputSchema = z.object({
  panelId: boardPanelId, name: productNameSchema, expectedRevision: boardRevision,
}).strict();
/** `personalBoards.attach`: adds an existing panel the caller may read; nothing is copied. */
export const personalBoardAttachInputSchema = z.object({ panelId: boardPanelId }).strict();
/** `personalBoards.detach`: removes the tab from the caller's list only; the panel is never deleted. */
export const personalBoardDetachInputSchema = z.object({ panelId: boardPanelId }).strict();
/** `personalBoards.delete`: deletes the caller's own personal panel (and its tab) with its unused personal dependencies. */
export const personalBoardDeleteInputSchema = z.object({ panelId: boardPanelId, expectedRevision: boardRevision }).strict();
/** create, rename, attach, detach and delete return the affected board and the resulting tab list. */
export const personalBoardChangeResultSchema = z.object({
  panelId: boardPanelId,
  boards: personalBoardsResponseSchema,
}).strict();
export type PersonalBoardChangeResult = z.infer<typeof personalBoardChangeResultSchema>;

/**
 * `personalBoards.savePanel`: the caller's confirmed save of a candidate they previewed (hand-written or produced by an agent
 * turn) for one personal board. `expectedRevision` is the revision the candidate was based on; a newer stored revision is a
 * conflict, never an overwrite. `projections` are the personal projections the panel adds or changes, each with the revision
 * it was based on (`0` for a new one). Only an interactive login of the board's owner may run it.
 */
export const personalBoardSavePanelInputSchema = panelDefinitionContentSchema.extend({
  panelId: boardPanelId,
  expectedRevision: boardRevision,
  projections: z.array(z.object({
    id: domainProductIdSchema,
    expectedRevision: z.number().int().nonnegative(),
    // The save owner runs the canonical projection refinement and reports its issues.
    definition: productProjectionInputSchema.innerType(),
  }).strict()).max(200).default([]),
}).strict();
export type PersonalBoardSavePanelInput = z.infer<typeof personalBoardSavePanelInputSchema>;
export const personalBoardSavePanelResultSchema = z.object({
  panelId: boardPanelId,
  revision: boardRevision,
  projectionIds: z.array(domainProductIdSchema),
}).strict();

/** A dependency that only its owner can use; any one of these blocks publishing a copy. */
export const personalDependencySchema = z.object({
  kind: z.enum(["PANEL", "PROJECTION", "METRIC", "READ_FUNCTION"]),
  id: z.string().min(1),
  name: z.string(),
}).strict();
export type PersonalDependency = z.infer<typeof personalDependencySchema>;
/** `personalBoards.promoteToApp`: copy the board's standard definition under new public IDs as an application draft. */
export const personalBoardPromoteInputSchema = z.object({ panelId: boardPanelId, name: productNameSchema.optional() }).strict();
export const personalBoardPromoteResultSchema = z.object({ applicationId: z.string().min(1), panelId: z.string().min(1) }).strict();
/** The refusal returned instead of a copy when personal dependencies remain; the personal board is unchanged. */
export const PERSONAL_DEPENDENCIES_BLOCK_PROMOTION = "PERSONAL_DEPENDENCIES_BLOCK_PROMOTION";
export const personalBoardPromotionBlockedSchema = z.object({
  code: z.literal(PERSONAL_DEPENDENCIES_BLOCK_PROMOTION),
  dependencies: z.array(personalDependencySchema).min(1),
}).strict();
