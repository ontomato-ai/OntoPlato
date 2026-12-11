import { z } from "zod";
import type { PanelFormSaveInput } from "@ontomato/contracts/panel-projection";
import { APPLICATION, APPLICATION_PUBLISH_BUILDER_SOURCE } from "@ontomato/contracts/platform-object-types";
import { workspaceCommitSchema, workspaceIdSchema, workspaceRestoreSchema } from "@ontomato/contracts/workspaces";
import { HttpError } from "../../utils/errors";
import { zodIssuesToFieldErrors } from "../../utils/zod-field-errors";
import type { JavaPanelReadResult } from "../product-panels/java-panel-reads";
import { formatApplicationOpeningAccess } from "../product-panels/application-catalogue";
import type { OperationOwner, OwnerOperationCalls, PanelOwnerReceipt } from "../product-panels/owner-operation";
import type {
  PanelOperationAvailability, PanelOperationAvailabilityTarget, PanelOperationFactsContext, PanelOperationHost, PanelRecordTarget,
} from "../product-panels/server-operations";
import { builderDraftFieldsSchema, builderPublishFieldsSchema } from "./application-panel-reads";
import { builderOperationText } from "./project-operation-locales";
import {
  builderRestoreBlock, builderRollbackBlock, createDraftProject, deleteApplicationBuilderDraft, getBuilderProject, getBuilderProjectStatus,
  listApplicationBuilderReleases, listBuilderUncommittedFiles, prepareBuilderProjectFacts, publishApplicationBuilderSource, readBuilderProjectDrift, readBuilderProjectStatus,
  readBuilderSourceReleases, restoreApplicationSourceCommit, rollbackApplicationBuilderRelease, syncApplicationBuilderSource,
  updateBuilderProjectMeta, type AuthorizedProjectContext,
} from "./project-service";

import { exportBuilderPackage, importBuilderPackage, inspectBuilderPackage } from "./package-service";
import type { PanelUploadedFile } from "../product-panels/upload-store";

export const releaseInput = z.object({ releaseId: workspaceIdSchema }).strict();
const appRef = (primaryKey: string) => ({ objectType: APPLICATION, primaryKey });
const builderText = (locale: string | undefined, key: string, params?: Record<string, string | number>) =>
  builderOperationText(locale, `panels.appBuilder.${key}`, params);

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
  return key ? { reason: builderText(locale, key) } : undefined;
}

/** Only an unpublished draft deletes, and not while its workspace is busy; builder project rows carry both. */
const deleteDraftAvailability: PanelOperationAvailability<undefined, { published: boolean; busy: boolean }> = {
  read: builderProjectRead(projectStatus, ({ published, busy }) => ({ published, busy })),
  row: row => ({ published: row.fields.published === true, busy: row.fields.busy === true }),
  refuse: ({ facts: { published, busy }, locale }) => published ? { reason: builderText(locale, "draftOnly") }
    : busy ? { reason: builderText(locale, "busyDeleteDraft") } : undefined,
};

const rollbackAvailability: PanelOperationAvailability<undefined, Parameters<typeof builderRollbackBlock>[0]> = {
  read: builderProjectRead(projectReleaseState, state => state),
  refuse: ({ facts, params, locale }) => blocked(builderRollbackBlock(facts, params.releaseId), locale),
};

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
  if (!parsed.success) throw new HttpError(409, builderText(locale, "uncommittedChanged"), "UNCOMMITTED_CHANGED");
  return parsed.data.discard;
}

function formatUncommittedDiscardWarning(locale: string | undefined, files: readonly string[]): string | null {
  if (!files.length) return null;
  const separator = locale?.toLowerCase().startsWith("zh") ? "、" : ", ";
  const listed = files.slice(0, MAX_LISTED_UNCOMMITTED).join(separator);
  if (files.length <= MAX_LISTED_UNCOMMITTED) {
    return builderText(locale, "uncommittedDiscard", { files: listed });
  }
  return builderText(locale, "uncommittedDiscardMore", {
    files: listed,
    count: files.length,
    more: files.length - MAX_LISTED_UNCOMMITTED,
  });
}

type BuilderStatus = Awaited<ReturnType<typeof readBuilderProjectStatus>>;

const syncAvailability: PanelOperationAvailability<undefined, boolean> = {
  read: builderProjectRead(projectStatus, ({ busy }) => busy),
  refuse: ({ facts: busy, locale }) => blocked(busy ? "busySync" : undefined, locale),
};

const restoreAvailability: PanelOperationAvailability<undefined, BuilderStatus> = {
  read: builderProjectRead(projectStatus, status => status),
  refuse: ({ facts, params, locale }) => blocked(builderRestoreBlock(facts, params.commit), locale),
};

class FormValidationRefusal extends HttpError {
  constructor(readonly fieldErrors: ReturnType<typeof zodIssuesToFieldErrors>) {
    super(400, fieldErrors[0]!.message, "INVALID_REQUEST");
  }
}

async function formWrite<T>(locale: string | undefined, write: () => Promise<T>): Promise<T> {
  try {
    return await write();
  } catch (error) {
    if (!(error instanceof z.ZodError)) throw error;
    throw new FormValidationRefusal(zodIssuesToFieldErrors(error.issues, { locale }));
  }
}

function formRefusal(error: HttpError) {
  return {
    kind: "refusal" as const,
    code: error.code ?? "INVALID_REQUEST",
    message: error.message,
    ...(error instanceof FormValidationRefusal && { errors: error.fieldErrors }),
  };
}

const builderMetaPatchSchema = builderDraftFieldsSchema.partial({ name: true });

export const builderOperationCalls: OwnerOperationCalls = {
  reads: {
    exportPackage: ({ executor }, call) => exportBuilderPackage(executor.owner, executor.credentials, (call.target as PanelRecordTarget).primaryKey),
  },
  writes: {
    importPackage: ({ executor }, _target, input) => importBuilderPackage(executor.owner, executor.credentials, (input.file as PanelUploadedFile).bytes),
    createDraft: ({ executor, locale }, _target, input) => formWrite(locale, async () => {
      const body = builderDraftFieldsSchema.parse(input.values);
      const { appId } = await createDraftProject(executor.owner, executor.credentials, body);
      return { id: appId };
    }),
    updateMeta: ({ executor, locale }, target: PanelRecordTarget, input) => formWrite(locale, async () => {
      const { values, submittedFields } = input as PanelFormSaveInput;
      const submitted = submittedFields === undefined ? values
        : Object.fromEntries(Object.entries(values).filter(([field]) => submittedFields.includes(`/${field}`)));
      const schema = submittedFields === undefined || submittedFields.includes("/name")
        ? builderDraftFieldsSchema : builderMetaPatchSchema;
      await updateBuilderProjectMeta(executor.owner, executor.credentials, target.primaryKey, schema.parse(submitted));
    }),
    async restore({ executor }, target: PanelRecordTarget, input, _intentId, confirmation) {
      const discard = confirmedDiscard(confirmation?.basis, executor.credentials.locale);
      await restoreApplicationSourceCommit(executor.owner, executor.credentials, target.primaryKey,
        (input as z.infer<typeof workspaceRestoreSchema>).commit, discard);
    },
    sync: ({ executor }, target: PanelRecordTarget, _input, _intentId, confirmation) => syncApplicationBuilderSource(
      executor.owner, executor.credentials, target.primaryKey, confirmedDiscard(confirmation?.basis, executor.credentials.locale),
    ),
    publish: ({ executor, locale }, _target, input) => formWrite(locale, async (): Promise<PanelOwnerReceipt> => {
      const { appId, ...body } = builderPublishFieldsSchema.parse(input.values);
      const release = await publishApplicationBuilderSource(executor.owner, executor.credentials, appId, body);
      const message = release.openingAccess && formatApplicationOpeningAccess(release.openingAccess, executor.credentials.locale);
      return { kind: "success", data: release, ...(message && { message }) };
    }),
    deleteDraft: ({ executor }, target: PanelRecordTarget) => deleteApplicationBuilderDraft(executor.owner, executor.credentials, target.primaryKey),
    rollback: ({ executor }, target: PanelRecordTarget, input) => rollbackApplicationBuilderRelease(
      executor.owner, executor.credentials, target.primaryKey, (input as z.infer<typeof releaseInput>).releaseId,
    ),
  },
  refusals: {
    form: formRefusal,
    publish(error, host) {
      const key = error.code && PUBLISH_BLOCK_BY_CODE[error.code];
      return key ? { kind: "refusal", code: error.code!, message: builderText(host.executor.credentials.locale, key) }
        : formRefusal(error);
    },
  },
  labels: {
    async application({ initiator }, target) {
      const detail = await getBuilderProjectStatus(initiator.owner, initiator.credentials, target.primaryKey);
      return detail.name;
    },
  },
  availability: {
    deleteDraft: deleteDraftAvailability, rollback: rollbackAvailability, restore: restoreAvailability, sync: syncAvailability,
  },
  impacts: {
    async importPackage({ initiator, locale }, [call]) {
      const inspected = await inspectBuilderPackage(initiator.owner, initiator.credentials, (call.input.file as PanelUploadedFile).bytes);
      const dependencies = inspected.dependencyChecks.map(item => `${item.kind}: ${item.id} [${item.state}]`).join("; ") || builderText(locale, "packageNoDependencies");
      return {
        summary: builderText(locale, "packageImportImpact", { name: inspected.manifest.name, count: inspected.dependencies.length, dependencies }),
        total: 1, objects: [],
      };
    },
    async restore({ initiator, locale }, [call]) {
      const { primaryKey } = call.target as PanelRecordTarget;
      const { commit } = call.input as z.infer<typeof workspaceRestoreSchema>;
      const detail = await getBuilderProjectStatus(initiator.owner, initiator.credentials, primaryKey);
      const loc = locale ?? initiator.credentials.locale;
      if (!detail.materialized) throw new HttpError(409, builderText(loc, "notMaterialized"), "SOURCE_NOT_MATERIALIZED");
      if (detail.busy) throw new HttpError(409, builderText(loc, "busyRestore"), "WORKSPACE_BUSY");
      if (commit === detail.headCommit) throw new HttpError(409, builderText(loc, "currentCommit"), "CURRENT_COMMIT");
      const uncommitted = await listBuilderUncommittedFiles(initiator.owner, initiator.credentials, primaryKey);
      const warning = formatUncommittedDiscardWarning(loc, uncommitted);
      const base = builderText(loc, "restoreImpact", { name: detail.name, commit: commit.slice(0, 7) });
      return {
        summary: warning ? `${base} ${warning}` : base,
        total: 1,
        objects: [{ target: appRef(primaryKey), label: detail.name }],
        basis: { discard: uncommitted },
      };
    },

    async sync({ initiator, locale }, [call]) {
      const { primaryKey } = call.target as PanelRecordTarget;
      const detail = await getBuilderProjectStatus(initiator.owner, initiator.credentials, primaryKey);
      const loc = locale ?? initiator.credentials.locale;
      if (detail.busy) throw new HttpError(409, builderText(loc, "busySync"), "WORKSPACE_BUSY");
      const uncommitted = detail.materialized
        ? await listBuilderUncommittedFiles(initiator.owner, initiator.credentials, primaryKey)
        : [];
      const warning = formatUncommittedDiscardWarning(loc, uncommitted);
      const base = builderText(loc, "syncImpact", { name: detail.name });
      return {
        summary: warning ? `${base} ${warning}` : base,
        total: 1,
        objects: [{ target: appRef(primaryKey), label: detail.name }],
        basis: { discard: uncommitted },
      };
    },

    async deleteDraft({ initiator, locale }, [call]) {
      const { primaryKey } = call.target as PanelRecordTarget;
      const detail = await getBuilderProjectStatus(initiator.owner, initiator.credentials, primaryKey);
      const loc = locale ?? initiator.credentials.locale;
      if (detail.published) throw new HttpError(409, builderText(loc, "draftOnly"), "APPLICATION_PUBLISHED");
      if (detail.busy) throw new HttpError(409, builderText(loc, "busyDeleteDraft"), "WORKSPACE_BUSY");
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
        summary: builderText(loc, "deleteDraftImpact", { name: detail.name, count }),
        total: count + 1,
        objects: [{ target: appRef(primaryKey), label: detail.name }],
      };
    },
    async rollback({ initiator, locale }, [call]) {
      const { primaryKey } = call.target as PanelRecordTarget;
      const { releaseId } = call.input as z.infer<typeof releaseInput>;
      const loc = locale ?? initiator.credentials.locale;
      const [detail, releases] = await Promise.all([
        getBuilderProject(initiator.owner, initiator.credentials, primaryKey),
        listApplicationBuilderReleases(initiator.owner, initiator.credentials, primaryKey),
      ]);
      if (detail.drift.hasDrift) throw new HttpError(409, builderText(loc, "driftBlocking"), "APPLICATION_SOURCE_DRIFT");
      if (detail.currentReleaseId === releaseId) throw new HttpError(409, builderText(loc, "currentRelease"), "CURRENT_RELEASE");
      const targetRelease = releases.find(r => r.id === releaseId);
      if (!targetRelease) throw new HttpError(404, builderText(loc, "releaseMissing"), "NOT_FOUND");
      return {
        summary: builderText(loc, "rollbackImpact", { name: detail.name, commit: targetRelease.commitId.slice(0, 7) }),
        total: 1,
        objects: [{ target: appRef(primaryKey), label: detail.name }],
      };
    },
  },
};

export const builderFormHooks: NonNullable<OperationOwner["formHooks"]> = {
  [APPLICATION_PUBLISH_BUILDER_SOURCE]: {
    async prepareCall({ executor, locale }: PanelOperationHost, call, { agentRun }) {
      if (!agentRun || executor.credentials.executionKind === "preview") return call;
      const { appId, commit } = builderPublishFieldsSchema.parse(call.input.values);
      let frozenCommit: string;
      if (commit) {
        frozenCommit = workspaceCommitSchema.parse(commit);
      } else {
        const status = await getBuilderProjectStatus(executor.owner, executor.credentials, appId);
        if (!status.materialized || !status.headCommit) {
          throw new HttpError(409, builderText(locale ?? executor.credentials.locale, "notMaterialized"), "SOURCE_NOT_MATERIALIZED");
        }
        frozenCommit = workspaceCommitSchema.parse(status.headCommit);
      }
      return {
        ...call,
        input: {
          ...call.input,
          values: {
            ...call.input.values as Record<string, unknown>,
            commit: frozenCommit,
          },
        },
      };
    },
    async describeConfirmation({ initiator, locale }: PanelOperationHost, call) {
      const { appId, name, commit } = builderPublishFieldsSchema.parse(call.input.values);
      const loc = locale ?? initiator.credentials.locale;
      const appName = name?.trim()
        || (await getBuilderProjectStatus(initiator.owner, initiator.credentials, appId)).name;
      return {
        target: appName,
        ...(commit ? { summary: builderText(loc, "publishConfirmationSummary", { name: appName, commit: commit.slice(0, 7) }) } : {}),
      };
    },
    supersedesPending({ executor, locale }: PanelOperationHost, call, outcome, source) {
      if (outcome.kind !== "success" || source.kind !== "human") return null;
      const { appId } = builderPublishFieldsSchema.parse(call.input.values);
      return {
        handlerRef: APPLICATION_PUBLISH_BUILDER_SOURCE,
        matchInputValues: { appId },
        code: "COMPLETED_IN_DRAWER",
        message: builderText(locale ?? executor.credentials.locale, "completedInDrawer"),
      };
    },
  },
};
