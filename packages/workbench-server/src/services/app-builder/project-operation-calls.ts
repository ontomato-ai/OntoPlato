import { z } from "zod";
import { APPLICATION } from "@ontomato/contracts/platform-object-types";
import { workspaceIdSchema } from "@ontomato/contracts/workspaces";
import { tForLocale } from "../../i18n";
import { HttpError } from "../../utils/errors";
import { zodIssuesToFieldErrors } from "../../utils/zod-field-errors";
import type { JavaPanelReadResult } from "../product-panels/java-panel-reads";
import type { OwnerOperationCalls } from "../product-panels/owner-operation";
import type {
  PanelOperationAvailability, PanelOperationAvailabilityTarget, PanelOperationFactsContext, PanelRecordTarget,
} from "../product-panels/server-operations";
import { builderDraftFieldsSchema } from "./application-panel-reads";
import { builderOperationText } from "./project-operation-locales";
import {
  builderRollbackBlock, createDraftProject, deleteApplicationBuilderDraft, getBuilderProject, getBuilderProjectStatus,
  listApplicationBuilderReleases, prepareBuilderProjectFacts, readBuilderProjectDrift, readBuilderProjectStatus,
  readBuilderSourceReleases, rollbackApplicationBuilderRelease, type AuthorizedProjectContext,
} from "./project-service";

export const releaseInput = z.object({ releaseId: workspaceIdSchema }).strict();
const appRef = (primaryKey: string) => ({ objectType: APPLICATION, primaryKey });
const builderText = (locale: string | undefined, key: string, params?: Record<string, string | number>) =>
  builderOperationText(locale, `panels.appBuilder.${key}`, params);
const text = (locale: string | undefined, key: string) => tForLocale(locale, `panels.appBuilder.${key}`);

/** A builder project's workspace status. */
export const projectStatus = {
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
export function builderProjectRead<Project, Facts>(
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

export function blocked(key: string | undefined, locale?: string) {
  return key ? { reason: text(locale, key) } : undefined;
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
  refuse: ({ facts, params, locale }) => {
    const key = builderRollbackBlock(facts, params.releaseId);
    return key === "currentRelease" ? { reason: builderText(locale, key) } : blocked(key, locale);
  },
};

function draftFields(input: Record<string, unknown>, locale?: string) {
  const parsed = builderDraftFieldsSchema.safeParse(input.values);
  if (!parsed.success) {
    const errors = zodIssuesToFieldErrors(parsed.error.issues, { locale });
    throw new HttpError(400, errors[0]!.message, "INVALID_REQUEST", errors);
  }
  return parsed.data;
}

export const builderOperationCalls: OwnerOperationCalls = {
  writes: {
    async createDraft({ executor, locale }, _target, input) {
      const body = draftFields(input, locale);
      const { appId } = await createDraftProject(executor.owner, executor.credentials, body);
      return { id: appId };
    },
    deleteDraft: ({ executor }, target) => deleteApplicationBuilderDraft(executor.owner, executor.credentials, target.primaryKey),
    rollback: ({ executor }, target, input) => rollbackApplicationBuilderRelease(
      executor.owner, executor.credentials, target.primaryKey, (input as z.infer<typeof releaseInput>).releaseId,
    ),
  },
  refusals: {
    draft: error => ({
      kind: "refusal", code: error.code ?? "INVALID_REQUEST", message: error.message,
      ...(error.code === "INVALID_REQUEST" && error.details !== undefined && {
        errors: error.details as ReturnType<typeof zodIssuesToFieldErrors>,
      }),
    }),
  },
  labels: {
    async application({ initiator }, target) {
      const detail = await getBuilderProjectStatus(initiator.owner, initiator.credentials, target.primaryKey);
      return detail.name;
    },
  },
  availability: { deleteDraft: deleteDraftAvailability, rollback: rollbackAvailability },
  impacts: {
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
      const { releaseId } = releaseInput.parse(call.input);
      const loc = locale ?? initiator.credentials.locale;
      const [detail, releases] = await Promise.all([
        getBuilderProject(initiator.owner, initiator.credentials, primaryKey),
        listApplicationBuilderReleases(initiator.owner, initiator.credentials, primaryKey),
      ]);
      if (detail.drift.hasDrift) throw new HttpError(409, text(loc, "driftBlocking"), "APPLICATION_SOURCE_DRIFT");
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
