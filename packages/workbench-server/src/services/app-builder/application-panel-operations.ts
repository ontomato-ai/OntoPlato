import { z } from "zod";
import { initialEntryOpeningResultSchema } from "@ontomato/contracts/entry-dependencies";
import type { RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import { domainApplicationIconSchema } from "@ontomato/contracts/application-icons";
import { panelFormSaveInputSchema } from "@ontomato/contracts/panel-projection";
import { panelFormTargetSchema } from "@ontomato/contracts/panel-manifest";
import {
  APPLICATION,
  APPLICATION_CREATE_DRAFT,
  APPLICATION_DELETE_DRAFT,
  APPLICATION_PUBLISH_BUILDER_SOURCE,
  APPLICATION_RESTORE_SOURCE_COMMIT,
  APPLICATION_ROLLBACK_BUILDER_RELEASE,
  APPLICATION_SYNC_BUILDER_SOURCE,
  APPLICATION_UPDATE_BUILDER_META,
} from "@ontomato/contracts/platform-object-types";
import { workspaceCommitSchema, workspaceIdSchema, workspaceRestoreSchema } from "@ontomato/contracts/workspaces";
import { supportedLocales, tForLocale } from "../../i18n";
import { HttpError } from "../../utils/errors";
import { zodIssuesToFieldErrors } from "../../utils/zod-field-errors";
import { applicationCatalogueClient, formatApplicationOpeningAccess } from "../product-panels/application-catalogue";
import type { JavaPanelReadResult } from "../product-panels/java-panel-reads";
import type {
  PanelOperationAvailability,
  PanelOperationAvailabilityTarget,
  PanelOperationFactsContext,
  PanelOperationHost,
  PanelOperationTarget,
  PanelRecordTarget,
  PanelWriteServerOperation,
  SinglePanelOperationOutcome,
} from "../product-panels/server-operations";
import {
  authorizeBuilderProject,
  builderRestoreBlock,
  builderRollbackBlock,
  prepareBuilderProjectFacts,
  readBuilderProjectDrift,
  readBuilderProjectStatus,
  readBuilderSourceReleases,
  createDraftProject,
  deleteApplicationBuilderDraft,
  getBuilderProject,
  getBuilderProjectStatus,
  listApplicationBuilderReleases,
  listBuilderUncommittedFiles,
  publishApplicationBuilderSource,
  restoreApplicationSourceCommit,
  rollbackApplicationBuilderRelease,
  syncApplicationBuilderSource,
  updateDraftProjectMeta,
  type AuthorizedProjectContext,
} from "./project-service";
import { builderDraftFieldsSchema, builderPublishFieldsSchema } from "./application-panel-reads";

const appIdSchema = z.string().min(1).max(128);
const appTarget = z.object({
  kind: z.literal("object"),
  objectType: z.literal(APPLICATION),
  primaryKey: appIdSchema,
}).strict();
const empty = z.object({}).strict();
const releaseInput = z.object({ releaseId: workspaceIdSchema }).strict();
const publicationResult = z.object({
  appId: z.string(),
  releaseId: workspaceIdSchema,
  commit: workspaceRestoreSchema.shape.commit,
  openingAccess: initialEntryOpeningResultSchema.optional(),
}).strict();
const syncResult = z.object({
  commit: z.string(),
  hasConflicts: z.boolean(),
  conflictFiles: z.array(z.string()),
  mergedPaths: z.array(z.string()),
}).strict();

const binding = (id: string) => ({ kind: "PlatformOperation" as const, id });
const appRef = (primaryKey: string) => ({ objectType: APPLICATION, primaryKey });
const draftInput = (input: Record<string, unknown>) => panelFormSaveInputSchema.parse(input).values;

function text(locale: string | undefined, key: string, params?: Record<string, string | number>) {
  return tForLocale(locale, `panels.appBuilder.${key}`, params);
}

function success(appId: string, data: RuntimeJsonObject = {}): SinglePanelOperationOutcome {
  return {
    kind: "success",
    data,
    affected: {
      objects: [appRef(appId)],
      objectTypes: [APPLICATION],
    },
  };
}

async function execute(locale: string | undefined, run: () => Promise<SinglePanelOperationOutcome>): Promise<SinglePanelOperationOutcome> {
  try {
    return await run();
  } catch (error) {
    if (error instanceof HttpError && error.status < 500) {
      return { kind: "refusal", code: error.code ?? "INVALID_REQUEST", message: error.message };
    }
    if (error instanceof z.ZodError) {
      const errors = zodIssuesToFieldErrors(error.issues, { locale });
      return { kind: "refusal", code: "INVALID_REQUEST", message: errors[0]!.message, errors };
    }
    throw error;
  }
}

const PUBLISH_BLOCK_BY_CODE: Readonly<Record<string, string>> = {
  SOURCE_NOT_MATERIALIZED: "notMaterialized",
  APPLICATION_SOURCE_DRIFT: "driftBlocking",
  SOURCE_MERGE_CONFLICTS: "conflictsBlocking",
  COMMIT_NOT_PUBLISHABLE: "commitNotPublishable",
};

const MAX_LISTED_UNCOMMITTED = 20;

/** The uncommitted files a confirmed restore or sync was shown it would discard; its execution compares them again. */
const discardBasisSchema = z.object({ discard: z.array(z.string()) }).strict();

function confirmedDiscard(basis: unknown, locale: string | undefined): readonly string[] {
  const parsed = discardBasisSchema.safeParse(basis);
  // Without what the person was shown there is nothing they agreed to discard.
  if (!parsed.success) throw new HttpError(409, text(locale, "uncommittedChanged"), "UNCOMMITTED_CHANGED");
  return parsed.data.discard;
}

function formatUncommittedDiscardWarning(locale: string | undefined, files: readonly string[]): string | null {
  if (!files.length) return null;
  const separator = locale?.toLowerCase().startsWith("zh") ? "、" : ", ";
  const listed = files.slice(0, MAX_LISTED_UNCOMMITTED).join(separator);
  if (files.length <= MAX_LISTED_UNCOMMITTED) {
    return text(locale, "uncommittedDiscard", { files: listed });
  }
  return text(locale, "uncommittedDiscardMore", {
    files: listed,
    count: files.length,
    more: files.length - MAX_LISTED_UNCOMMITTED,
  });
}

const appActionBase = {
  kind: "action",
  effect: "write",
  batch: false,
  targetType: APPLICATION,
  targetSchema: appTarget,
  targetInput: "app",
  async targetLabel(host: PanelOperationHost, target: PanelRecordTarget) {
    const detail = await getBuilderProjectStatus(host.initiator.owner, host.initiator.credentials, target.primaryKey);
    return detail.name;
  },
} as const;

const appFormSaveBase = {
  kind: "form.save",
  effect: "write",
  batch: false,
  targetType: APPLICATION,
  targetSchema: appTarget,
  inputSchema: panelFormSaveInputSchema,
  draftInput,
} as const;

type BuilderStatus = Awaited<ReturnType<typeof readBuilderProjectStatus>>;

/** A builder project's workspace status. */
const projectStatus = {
  live: false, read: (ctx: AuthorizedProjectContext, _domainId: string, locale?: string) => readBuilderProjectStatus(ctx, locale),
};
/** What a rollback is judged on: the live application's drift and the current release. */
const projectReleaseState = {
  live: true,
  read: async (ctx: AuthorizedProjectContext, domainId: string, locale?: string) => ({
    drift: readBuilderProjectDrift(ctx, locale),
    currentReleaseId: ctx.published && ctx.project ? (await readBuilderSourceReleases(domainId, ctx))[0]?.id ?? null : null,
  }),
};

/** Builder project facts per application: the catalogue read each project's context needs (none for the reader's own draft). */
function builderProjectRead<Project, Facts>(
  project: { live: boolean; read(ctx: AuthorizedProjectContext, domainId: string, locale?: string): Promise<Project> },
  facts: (project: Project) => Facts,
) {
  return async (targets: readonly PanelOperationAvailabilityTarget[], { owner, locale }: PanelOperationFactsContext) => {
    const prepared = await Promise.all(targets.map(target =>
      prepareBuilderProjectFacts(owner, target!.primaryKey, { live: project.live })));
    return {
      reads: prepared.flatMap(item => item.facts),
      async facts(results: readonly JavaPanelReadResult[]) {
        let index = 0;
        const own = prepared.map(item => results.slice(index, index += item.facts.length));
        return Promise.all(prepared.map(async (item, at) =>
          facts(await project.read(await item.context(own[at]!), owner.domainId, locale))));
      },
    };
  };
}

function blocked(key: string | undefined, locale?: string) {
  return key ? { reason: text(locale, key) } : undefined;
}

const syncAvailability: PanelOperationAvailability<undefined, boolean> = {
  read: builderProjectRead(projectStatus, ({ busy }) => busy),
  refuse: ({ facts: busy, locale }) => blocked(busy ? "busySync" : undefined, locale),
};

/** Only an unpublished draft deletes, and not while its workspace is busy; builder project rows carry both. */
const deleteDraftAvailability: PanelOperationAvailability<undefined, { published: boolean; busy: boolean }> = {
  read: builderProjectRead(projectStatus, ({ published, busy }) => ({ published, busy })),
  row: row => ({ published: row.fields.published === true, busy: row.fields.busy === true }),
  refuse: ({ facts: { published, busy }, locale }) => blocked(published ? "draftOnly" : busy ? "busyDeleteDraft" : undefined, locale),
};

const restoreAvailability: PanelOperationAvailability<undefined, BuilderStatus> = {
  read: builderProjectRead(projectStatus, status => status),
  refuse: ({ facts, params, locale }) => blocked(builderRestoreBlock(facts, params.commit), locale),
};

const rollbackAvailability: PanelOperationAvailability<undefined, Parameters<typeof builderRollbackBlock>[0]> = {
  read: builderProjectRead(projectReleaseState, state => state),
  refuse: ({ facts, params, locale }) => blocked(builderRollbackBlock(facts, params.releaseId), locale),
};

export const applicationBuilderServerOperations = [
  {
    ...appFormSaveBase,
    targetSchema: panelFormTargetSchema.options[1],
    create: true,
    handlerRef: APPLICATION_CREATE_DRAFT,
    binding: binding(APPLICATION_CREATE_DRAFT),
    labelKey: "panels.appBuilder.createDraft",
    resultSchema: z.object({ id: appIdSchema }).strict(),
    async execute({ executor, locale }: PanelOperationHost, _target: PanelOperationTarget, input: Record<string, unknown>) {
      return execute(locale, async () => {
        const body = builderDraftFieldsSchema.parse(draftInput(input));
        const created = await createDraftProject(executor.owner, executor.credentials, body);
        return {
          ...success(created.appId, { id: created.appId }),
          created: appRef(created.appId),
        };
      });
    },
  },
  {
    ...appFormSaveBase,
    handlerRef: APPLICATION_UPDATE_BUILDER_META,
    binding: binding(APPLICATION_UPDATE_BUILDER_META),
    labelKey: "panels.appBuilder.updateMeta",
    resultSchema: empty,
    async execute({ executor, locale }: PanelOperationHost, target: PanelOperationTarget, input: Record<string, unknown>) {
      return execute(locale, async () => {
        const { primaryKey } = appTarget.parse(target);
        const body = builderDraftFieldsSchema.parse(draftInput(input));
        const ctx = await authorizeBuilderProject(executor.owner, executor.credentials, primaryKey, { skipLiveRead: true });
        if (!ctx.published) {
          await updateDraftProjectMeta(executor.owner, executor.credentials, primaryKey, body);
          return success(primaryKey);
        }
        // Published applications update metadata through Java ApplicationCatalog identity API.
        const detail = await getBuilderProjectStatus(executor.owner, executor.credentials, primaryKey);
        if (body.icon && body.icon !== detail.icon) {
          domainApplicationIconSchema.parse(body.icon);
        }
        const locales = supportedLocales();
        const names = body.name.trim() === detail.name ? detail.names
          : Object.fromEntries(locales.map(locale => [locale, body.name.trim()]));
        const description = detail.descriptions[executor.credentials.locale ?? "en"] ?? Object.values(detail.descriptions)[0] ?? "";
        const descriptions = body.description !== undefined && body.description.trim() !== description
          ? (body.description.trim() ? Object.fromEntries(locales.map(locale => [locale, body.description!.trim()])) : {})
          : detail.descriptions;
        await applicationCatalogueClient(executor.credentials).saveIdentity(primaryKey, {
          names,
          descriptions,
          icon: body.icon ?? detail.icon,
        });
        return success(primaryKey);
      });
    },
  },
  {
    ...appActionBase,
    handlerRef: APPLICATION_DELETE_DRAFT,
    binding: binding(APPLICATION_DELETE_DRAFT),
    labelKey: "panels.appBuilder.deleteDraft",
    inputSchema: empty,
    resultSchema: empty,
    availability: deleteDraftAvailability,
    inspectImpact: {
      handlerRef: `${APPLICATION_DELETE_DRAFT}.inspect-impact`,
      async inspect({ initiator, locale }, [call]) {
        const { primaryKey } = appTarget.parse(call.target);
        const detail = await getBuilderProjectStatus(initiator.owner, initiator.credentials, primaryKey);
        const loc = locale ?? initiator.credentials.locale;
        if (detail.published) throw new HttpError(409, text(loc, "draftOnly"), "APPLICATION_PUBLISHED");
        if (detail.busy) throw new HttpError(409, text(loc, "busyDeleteDraft"), "WORKSPACE_BUSY");
        let count = 0;
        if (detail.workspaceId) {
          const { assistantService } = await import("../assistant/service");
          let cursor: string | undefined;
          do {
            const page = await assistantService.list(initiator.owner, { workspaceId: detail.workspaceId, cursor, limit: 100 });
            count += page.sessions.length;
            cursor = page.nextCursor ?? undefined;
          } while (cursor);
        }
        return {
          summary: text(loc, "deleteDraftImpact", { name: detail.name, count }),
          total: count + 1,
          objects: [{ target: appRef(primaryKey), label: detail.name }],
        };
      },
    },
    async execute({ executor, locale }: PanelOperationHost, target: PanelOperationTarget) {
      return execute(locale, async () => {
        const { primaryKey } = appTarget.parse(target);
        await deleteApplicationBuilderDraft(executor.owner, executor.credentials, primaryKey);
        return {
          kind: "success",
          data: {},
          affected: {
            objects: [],
            objectTypes: [APPLICATION],
            removed: [appRef(primaryKey)],
          },
        };
      });
    },
  },
  {
    ...appActionBase,
    handlerRef: APPLICATION_RESTORE_SOURCE_COMMIT,
    binding: binding(APPLICATION_RESTORE_SOURCE_COMMIT),
    labelKey: "panels.appBuilder.restoreCommit",
    inputSchema: workspaceRestoreSchema,
    resultSchema: empty,
    availability: restoreAvailability,
    inspectImpact: {
      handlerRef: `${APPLICATION_RESTORE_SOURCE_COMMIT}.inspect-impact`,
      async inspect({ initiator, locale }, [call]) {
        const { primaryKey } = appTarget.parse(call.target);
        const { commit } = workspaceRestoreSchema.parse(call.input);
        const detail = await getBuilderProjectStatus(initiator.owner, initiator.credentials, primaryKey);
        const loc = locale ?? initiator.credentials.locale;
        if (!detail.materialized) throw new HttpError(409, text(loc, "notMaterialized"), "SOURCE_NOT_MATERIALIZED");
        if (detail.busy) throw new HttpError(409, text(loc, "busyRestore"), "WORKSPACE_BUSY");
        if (commit === detail.headCommit) throw new HttpError(409, text(loc, "currentCommit"), "CURRENT_COMMIT");
        const uncommitted = await listBuilderUncommittedFiles(initiator.owner, initiator.credentials, primaryKey);
        const warning = formatUncommittedDiscardWarning(loc, uncommitted);
        const base = text(loc, "restoreImpact", { name: detail.name, commit: commit.slice(0, 7) });
        return {
          summary: warning ? `${base} ${warning}` : base,
          total: 1,
          objects: [{ target: appRef(primaryKey), label: detail.name }],
          basis: { discard: uncommitted },
        };
      },
    },
    async execute({ executor, locale }: PanelOperationHost, target: PanelOperationTarget, input: Record<string, unknown>, _intentId: string, basis?: unknown) {
      return execute(locale, async () => {
        const { primaryKey } = appTarget.parse(target);
        const { commit } = workspaceRestoreSchema.parse(input);
        const discard = confirmedDiscard(basis, executor.credentials.locale);
        await restoreApplicationSourceCommit(executor.owner, executor.credentials, primaryKey, commit, discard);
        return success(primaryKey);
      });
    },
  },
  {
    ...appActionBase,
    handlerRef: APPLICATION_SYNC_BUILDER_SOURCE,
    binding: binding(APPLICATION_SYNC_BUILDER_SOURCE),
    labelKey: "panels.appBuilder.syncSource",
    inputSchema: empty,
    resultSchema: syncResult,
    availability: syncAvailability,
    inspectImpact: {
      handlerRef: `${APPLICATION_SYNC_BUILDER_SOURCE}.inspect-impact`,
      async inspect({ initiator, locale }, [call]) {
        const { primaryKey } = appTarget.parse(call.target);
        const detail = await getBuilderProjectStatus(initiator.owner, initiator.credentials, primaryKey);
        const loc = locale ?? initiator.credentials.locale;
        if (detail.busy) throw new HttpError(409, text(loc, "busySync"), "WORKSPACE_BUSY");
        const uncommitted = detail.materialized
          ? await listBuilderUncommittedFiles(initiator.owner, initiator.credentials, primaryKey)
          : [];
        const warning = formatUncommittedDiscardWarning(loc, uncommitted);
        const base = text(loc, "syncImpact", { name: detail.name });
        return {
          summary: warning ? `${base} ${warning}` : base,
          total: 1,
          objects: [{ target: appRef(primaryKey), label: detail.name }],
          basis: { discard: uncommitted },
        };
      },
    },
    async execute({ executor, locale }: PanelOperationHost, target: PanelOperationTarget, _input: Record<string, unknown>, _intentId: string, basis?: unknown) {
      return execute(locale, async () => {
        const { primaryKey } = appTarget.parse(target);
        const discard = confirmedDiscard(basis, executor.credentials.locale);
        const result = await syncApplicationBuilderSource(executor.owner, executor.credentials, primaryKey, discard);
        return success(primaryKey, result);
      });
    },
  },
  {
    ...appFormSaveBase,
    targetSchema: panelFormTargetSchema.options[1],
    create: true,
    handlerRef: APPLICATION_PUBLISH_BUILDER_SOURCE,
    binding: binding(APPLICATION_PUBLISH_BUILDER_SOURCE),
    labelKey: "panels.appBuilder.publish",
    resultSchema: publicationResult,
    async prepareCall({ executor, locale }: PanelOperationHost, call, { agentRun }) {
      if (!agentRun || executor.credentials.executionKind === "preview") return call;
      const raw = panelFormSaveInputSchema.parse(call.input);
      const { appId, commit } = builderPublishFieldsSchema.parse(raw.values);
      let frozenCommit: string;
      if (commit) {
        frozenCommit = workspaceCommitSchema.parse(commit);
      } else {
        const status = await getBuilderProjectStatus(executor.owner, executor.credentials, appId);
        if (!status.materialized || !status.headCommit) {
          throw new HttpError(409, text(locale ?? executor.credentials.locale, "notMaterialized"), "SOURCE_NOT_MATERIALIZED");
        }
        frozenCommit = workspaceCommitSchema.parse(status.headCommit);
      }
      return {
        ...call,
        input: {
          ...call.input,
          values: {
            ...raw.values,
            commit: frozenCommit,
          },
        },
      };
    },
    async describeConfirmation({ initiator, locale }: PanelOperationHost, call) {
      const { appId, name, commit } = builderPublishFieldsSchema.parse(draftInput(call.input));
      const loc = locale ?? initiator.credentials.locale;
      const appName = name?.trim()
        || (await getBuilderProjectStatus(initiator.owner, initiator.credentials, appId)).name;
      return {
        target: appName,
        ...(commit ? { summary: text(loc, "publishConfirmationSummary", { name: appName, commit: commit.slice(0, 7) }) } : {}),
      };
    },
    supersedesPending({ executor, locale }: PanelOperationHost, call, outcome, source) {
      if (outcome.kind !== "success" || source.kind !== "human") return null;
      const { appId } = builderPublishFieldsSchema.parse(draftInput(call.input));
      return {
        handlerRef: APPLICATION_PUBLISH_BUILDER_SOURCE,
        matchInputValues: { appId },
        code: "COMPLETED_IN_DRAWER",
        message: tForLocale(locale ?? executor.credentials.locale, "panels.confirmation.completedInDrawer"),
      };
    },
    async execute({ executor, locale }: PanelOperationHost, _target: PanelOperationTarget, input: Record<string, unknown>) {
      return execute(locale, async () => {
        const { appId, ...body } = builderPublishFieldsSchema.parse(draftInput(input));
        let release;
        try {
          release = await publishApplicationBuilderSource(executor.owner, executor.credentials, appId, body);
        } catch (error) {
          if (error instanceof HttpError && error.code) {
            const blockKey = PUBLISH_BLOCK_BY_CODE[error.code];
            if (blockKey) {
              return { kind: "refusal", code: error.code, message: text(executor.credentials.locale, blockKey) };
            }
          }
          throw error;
        }
        const result = success(appId, release);
        const { openingAccess } = release;
        if (!openingAccess) return result;
        const message = formatApplicationOpeningAccess(openingAccess, executor.credentials.locale);
        return message ? { ...result, message } : result;
      });
    },
  },
  {
    ...appActionBase,
    handlerRef: APPLICATION_ROLLBACK_BUILDER_RELEASE,
    binding: binding(APPLICATION_ROLLBACK_BUILDER_RELEASE),
    labelKey: "panels.appBuilder.rollbackRelease",
    inputSchema: releaseInput,
    resultSchema: publicationResult,
    availability: rollbackAvailability,
    inspectImpact: {
      handlerRef: `${APPLICATION_ROLLBACK_BUILDER_RELEASE}.inspect-impact`,
      async inspect({ initiator, locale }, [call]) {
        const { primaryKey } = appTarget.parse(call.target);
        const { releaseId } = releaseInput.parse(call.input);
        const loc = locale ?? initiator.credentials.locale;
        const [detail, releases] = await Promise.all([
          getBuilderProject(initiator.owner, initiator.credentials, primaryKey),
          listApplicationBuilderReleases(initiator.owner, initiator.credentials, primaryKey),
        ]);
        if (detail.drift.hasDrift) throw new HttpError(409, text(loc, "driftBlocking"), "APPLICATION_SOURCE_DRIFT");
        if (detail.currentReleaseId === releaseId) throw new HttpError(409, text(loc, "currentRelease"), "CURRENT_RELEASE");
        const targetRelease = releases.find(r => r.id === releaseId);
        if (!targetRelease) throw new HttpError(404, text(loc, "releaseMissing"), "NOT_FOUND");
        return {
          summary: text(loc, "rollbackImpact", { name: detail.name, commit: targetRelease.commitId.slice(0, 7) }),
          total: 1,
          objects: [{ target: appRef(primaryKey), label: detail.name }],
        };
      },
    },
    async execute({ executor, locale }: PanelOperationHost, target: PanelOperationTarget, input: Record<string, unknown>) {
      return execute(locale, async () => {
        const { primaryKey } = appTarget.parse(target);
        const { releaseId } = releaseInput.parse(input);
        const release = await rollbackApplicationBuilderRelease(executor.owner, executor.credentials, primaryKey, releaseId);
        return success(primaryKey, release);
      });
    },
  },
] as const satisfies readonly PanelWriteServerOperation[];
