import { isUtf8 } from "node:buffer";
import { z } from "zod";
import { recommendApplicationIcon } from "@ontomato/contracts/application-icons";
import {
  panelReadParameterSchemas as paramsSchema,
  type PanelFormDescription,
  type PanelFormField,
  type PanelFormValues,
  type PanelRecord,
} from "@ontomato/contracts/panel-projection";
import {
  AGENT_SESSION,
  APPLICATION,
  APPLICATION_CREATE_DRAFT,
  APPLICATION_PUBLISH_BUILDER_SOURCE,
  APPLICATION_UPDATE_BUILDER_META,
  USER,
} from "@ontomato/contracts/platform-object-types";
import { applicationCatalogSchema, applicationDeclarationSchema } from "@ontomato/contracts/platform-identity";
import { workspaceNameSchema, workspacePageSchema, type WorkspaceCommit } from "@ontomato/contracts/workspaces";
import { tForLocale } from "../../i18n";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { cachedZodToRuntimeJsonSchema as jsonSchema } from "../../utils/zod-json-schema";
import type { AssistantOwner } from "../assistant/store";
import { APPLICATION_NAVIGATION_READ } from "../product-panels/application-catalogue";
import { formParams, localReadRegistration, ownerFactsRegistration, ownerReadRegistration, readyPayload, type RegisteredDataReadRegistration } from "../product-panels/registered-data-read";
import { withReadDirective } from "../product-panels/read-directive";
import { requireAppBuilderNavigation } from "./access";
import {
  builderProjectRowsSchema,
  builderPublishBlock,
  fileLanguageForPath,
  listApplicationBuilderReleases,
  mergeBuilderProjects,
  prepareBuilderProjectFacts,
  prepareBuilderProjectMetadataRead,
  readBuilderCommitEntryChoices,
  readBuilderCommitPage,
  readBuilderProjectDetail,
  readOtherActiveRunCount,
  readBuilderProjectStatus,
  readBuilderSourceCommits,
  readBuilderSourceDiff,
  readBuilderSourceFile,
  readBuilderSourceFiles,
  type AuthorizedProjectContext,
  type BuilderProjectDetail,
  type BuilderProjectSummary,
  type BuilderPublishEntryChoices,
} from "./project-service";

import { tForLocale as builderOperationText } from "../../i18n";

const shortCommit = (commit: string) => commit.slice(0, 7);
const POLICY_CHANGE_PERMISSION = "authorization.policies.change";
const policyChangeAvailabilitySchema = z.object({
  [POLICY_CHANGE_PERMISSION]: z.object({ allowed: z.boolean() }),
});

export const builderDraftFieldsSchema = z.object({
  name: workspaceNameSchema.shape.name,
  description: z.string().max(1000).optional(),
  icon: applicationDeclarationSchema.shape.icon.optional(),
  coauthorIds: z.array(z.string().min(1)).optional(),
}).strict();

export const builderPublishFieldsSchema = z.object({
  appId: z.string().min(1).max(128),
  name: workspaceNameSchema.shape.name.optional(),
  icon: applicationDeclarationSchema.shape.icon.optional(),
  /** Empty publishes the latest content. */
  commit: paramsSchema.workspaceCommit.nullish(),
  /** Entries to open to everyone in the domain on first publish (ignored on subsequent publishes). */
  initialOpenEntryIds: z.array(z.string().min(1)).optional(),
}).strict();

function formDescription(
  fields: PanelFormField[],
  values: PanelFormValues,
  operation: string,
  requestPath: string,
  bodySchema: PanelFormDescription["save"]["bodySchema"],
  errors: PanelFormDescription["errors"] = [],
): PanelFormDescription {
  return { fields, values, errors, save: { operation, path: requestPath, method: "POST", bodySchema } };
}

export class ApplicationBuilderReadAdapter {
  constructor(
    readonly owner: AssistantOwner,
    readonly credentials: AssistantCredentials,
  ) {}

  text(key: string, params?: Record<string, string | number>) {
    return tForLocale(this.credentials.locale, `panels.appBuilder.${key}`, params);
  }

  private fieldLabels(keys: readonly string[]) {
    return Object.fromEntries(keys.map(key => [key, this.text(`field.${key}`)]));
  }

  presentBuilderProjects(items: BuilderProjectSummary[]): PanelRecord[] {
    return items.map(item => ({
      className: APPLICATION,
      primaryKey: item.appId,
      label: item.name,
      fields: {
        id: item.appId,
        appId: item.appId,
        name: item.name,
        icon: item.icon,
        published: item.published,
        workspaceId: item.workspaceId ?? "",
        busy: item.busy,
        activeRunCount: item.activeRunCount,
        updatedAt: item.updatedAt,
        canMaintain: true,
        canEditEntries: item.canEditEntries,
        statusTag: item.busy ? this.text("statusBusy") : (!item.published ? this.text("unpublishedBadge") : ""),
      },
      tones: {
        busy: item.busy ? "warning" : "default",
        statusTag: item.busy ? "success" : (!item.published ? "info" : "default"),
      },
    }));
  }

  presentBuilderProject(detail: BuilderProjectDetail, otherActiveRunCount: number): PanelRecord {
    const outputs = {
      appId: detail.appId,
      name: detail.name,
      icon: detail.icon,
      published: detail.published,
      workspaceId: detail.workspaceId ?? "",
      busy: detail.busy,
      materialized: detail.materialized,
      sourceKind: detail.sourceKind,
      headCommit: detail.headCommit ?? "",
      shortHeadCommit: detail.headCommit ? shortCommit(detail.headCommit) : "",
      openPath: detail.openPath ?? "",
      managePath: detail.managePath ?? "",
      hasDrift: detail.drift.hasDrift,
      driftCount: detail.drift.items.length,
      hasConflicts: detail.hasConflicts,
      conflictCount: detail.conflictFiles.length,
                      canEditEntries: detail.canEditEntries,
      currentReleaseId: detail.currentReleaseId ?? "",
      activeRunCount: detail.activeRunCount,
      otherActiveRunCount,
      driftItemsJson: JSON.stringify(detail.drift.items),
      conflictFilesJson: JSON.stringify(detail.conflictFiles),
      previewEntriesJson: JSON.stringify(detail.previewEntries),
    };

    return {
      className: APPLICATION,
      primaryKey: detail.appId,
      label: detail.name,
      outputs,
      fieldLabels: this.fieldLabels([
        "shortHeadCommit",
        "busyLabel",
        "updatedAt",
      ]),
      fields: {
        ...outputs,
        busyLabel: this.text(detail.busy ? "statusBusy" : "idle"),
        updatedAt: detail.updatedAt,
        driftItems: { kind: "json", value: detail.drift.items.map(item => ({ ...item })) },
        conflictFiles: detail.conflictFiles,
        previewEntries: { kind: "json", value: detail.previewEntries.map(entry => ({ ...entry })) },
        foreignPanelIds: detail.foreignPanelIds,
        foreignProjectionIds: detail.foreignProjectionIds,
      },
      tones: {
        busyLabel: detail.busy ? "warning" : "default",
      },
    };
  }

  async presentBuilderSessions(project: AuthorizedProjectContext["project"], params: Record<string, unknown>) {
    if (!project) {
      return { rows: [] as PanelRecord[], hasMore: false };
    }
    const cursor = paramsSchema.cursor.optional().parse(params.cursor);
    const limit = paramsSchema.size.optional().parse(params.size)
      ?? paramsSchema.limit.optional().parse(params.limit)
      ?? 10;
    const { assistantService } = await import("../assistant/service");
    const archived = paramsSchema.builderSessionArchived.optional().parse(params.archived) === true;
    const page = await assistantService.list(this.owner, {
      workspaceId: project.workspaceId, cursor, limit, ...(archived ? { archived } : {}),
    });
    const rows: PanelRecord[] = page.sessions.map(session => {
      const status = session.latestRun?.status ?? "idle";
      const running = status === "running";
      const title = session.title || this.text("untitledSession");
      return {
        className: AGENT_SESSION,
        primaryKey: session.id,
        label: title,
        fields: {
          id: session.id,
          title,
          agentId: session.agentId,
          status,
          running,
          archived,
          runningDot: running ? this.text("statusBusy") : "",
          statusLabel: this.text(running ? "statusBusy" : `session.${status}`),
          updatedAt: session.updatedAt,
        },
        tones: {
          runningDot: "success",
          statusLabel: running ? "warning" : "default",
        },
      };
    });
    return {
      rows,
      hasMore: page.nextCursor !== null,
      ...(page.nextCursor ? { nextCursor: page.nextCursor } : {}),
    };
  }

  presentSourceFiles(files: Awaited<ReturnType<typeof readBuilderSourceFiles>>): PanelRecord[] {
    return files.map(file => {
      const language = fileLanguageForPath(file.path);
      const basename = file.path.split("/").pop() || file.path;
      return {
        primaryKey: file.path,
        label: basename,
        fields: {
          path: file.path,
          size: file.size,
          isText: !!language,
          language,
        },
      };
    });
  }

  presentSourceFile(file: Awaited<ReturnType<typeof readBuilderSourceFile>>): PanelRecord {
    const language = fileLanguageForPath(file.path);
    const isText = Boolean(language) && isUtf8(file.bytes);
    return {
      primaryKey: file.path,
      label: file.path,
      fields: {
        path: file.path,
        content: isText ? file.bytes.toString("utf8") : "",
        language,
        isText,
        binary: !isText,
        nonTextNotice: isText ? "" : this.text("notText"),
      },
    };
  }

  presentSourceCommits(page: Awaited<ReturnType<typeof readBuilderSourceCommits>>, offset: number) {
    const nextOffset = offset + page.items.length;
    return {
      rows: page.items.map(commit => ({
        primaryKey: commit.id,
        label: commit.message,
        fields: {
          id: commit.id,
          shortId: shortCommit(commit.id),
          parentId: commit.parentIds[0] ?? "",
          message: commit.message,
          isHead: commit.id === page.headCommit,
          createdAt: commit.createdAt,
        },
      })),
      hasMore: page.hasMore,
      ...(page.hasMore ? { nextCursor: String(nextOffset) } : {}),
    };
  }

  presentSourceDiff(appId: string, result: Awaited<ReturnType<typeof readBuilderSourceDiff>>): PanelRecord {
    if (!result.materialized) {
      return {
        primaryKey: appId,
        label: this.text("unmaterializedDiffHint"),
        fieldLabels: this.fieldLabels(["targetLabel", "comparisonLabel"]),
        fields: {
          content: "",
          targetLabel: this.text("unmaterializedDiffHint"),
          comparisonLabel: "",
          isEmpty: true,
          materialized: false,
        },
      };
    }
    const targetLabel = result.commit
      ? `${shortCommit(result.commit.id)} · ${result.commit.message}`
      : this.text("uncommitted");
    const comparisonLabel = result.from
      ? this.text(result.commit ? "comparedWith" : "workingComparedWith", { commit: shortCommit(result.from) })
      : this.text("initialCommit");
    return {
      primaryKey: appId,
      label: targetLabel,
      fieldLabels: this.fieldLabels(["targetLabel", "comparisonLabel"]),
      fields: {
        content: result.patch,
        targetLabel,
        comparisonLabel,
        isEmpty: !result.patch,
        materialized: true,
      },
    };
  }

  presentSourceReleases(releases: Awaited<ReturnType<typeof listApplicationBuilderReleases>>): PanelRecord[] {
    return releases.map(release => {
      const short = shortCommit(release.commitId);
      return {
        primaryKey: release.id,
        label: short,
        fields: {
          releaseId: release.id,
          appId: release.appId,
          commit: release.commitId,
          shortCommit: short,
          publishedBy: release.publishedBy,
          createdAt: release.createdAt,
          isCurrent: release.id === releases[0]?.id,
        },
      };
    });
  }

  presentBuilderCreateForm(values?: PanelFormValues): PanelFormDescription {
    const fields: PanelFormField[] = [
      {
        path: "/name",
        label: this.text("name"),
        required: true,
        readOnly: false,
        valueSchema: jsonSchema(builderDraftFieldsSchema.shape.name),
        control: { kind: "text" },
      },
      {
        path: "/description",
        label: this.text("description"),
        required: false,
        readOnly: false,
        valueSchema: jsonSchema(z.string().max(1000)),
        control: { kind: "text", multiline: true },
      },
      {
        path: "/icon",
        label: this.text("icon"),
        required: false,
        readOnly: false,
        valueSchema: { type: "string" },
        control: { kind: "application-icon" },
      },
    ];
    return formDescription(
      fields,
      { name: "", description: "", icon: recommendApplicationIcon("application"), ...values },
      APPLICATION_CREATE_DRAFT,
      "/api/app-builder/projects",
      jsonSchema(builderDraftFieldsSchema),
    );
  }

  presentBuilderMetaForm(
    appId: string,
    detail: Awaited<ReturnType<typeof readBuilderProjectStatus>>,
    values?: PanelFormValues,
  ) {
    const description = detail.descriptions[this.credentials.locale ?? "en"]
      ?? Object.values(detail.descriptions)[0]
      ?? "";
    const draftCoauthors = !detail.published ? (detail.coauthorIds ?? []) : undefined;
    const fields: PanelFormField[] = [
      {
        path: "/name",
        label: this.text("name"),
        required: true,
        readOnly: false,
        valueSchema: jsonSchema(builderDraftFieldsSchema.shape.name),
        control: { kind: "text" },
      },
      {
        path: "/description",
        label: this.text("description"),
        required: false,
        readOnly: false,
        valueSchema: jsonSchema(z.string().max(1000)),
        control: { kind: "text", multiline: true },
      },
      {
        path: "/icon",
        label: this.text("icon"),
        required: true,
        readOnly: false,
        valueSchema: { type: "string" },
        control: { kind: "application-icon" },
      },
      ...(!detail.published
        ? [{
            path: "/coauthorIds",
            label: this.text("coauthors"),
            required: false,
            readOnly: false,
            valueSchema: jsonSchema(z.array(z.string().min(1))),
            control: {
              kind: "reference" as const,
              objectType: USER,
              multiple: true,
            },
          }]
        : []),
    ];
    return formDescription(
      fields,
      {
        name: detail.name,
        description,
        icon: detail.icon,
        ...(draftCoauthors !== undefined && { coauthorIds: draftCoauthors }),
        ...values,
      },
      APPLICATION_UPDATE_BUILDER_META,
      `/api/app-builder/projects/${encodeURIComponent(appId)}/meta`,
      jsonSchema(builderDraftFieldsSchema),
    );
  }

  presentBuilderPublishForm(
    detail: BuilderProjectDetail,
    commits: readonly WorkspaceCommit[],
    values?: PanelFormValues,
    entryChoices?: BuilderPublishEntryChoices | null,
    changedField?: string | null,
    canChangePolicies = false,
  ): PanelFormDescription {
    const options = commits.map(commit => {
      const disabledReason = !commit.parentIds.length ? this.text("initialCommit") : null;
      return {
        value: commit.id,
        label: `${shortCommit(commit.id)} · ${commit.message}`,
        description: null,
        disabled: disabledReason !== null,
        disabledReason,
      };
    });
    const block = builderPublishBlock(detail);
    const blocked = detail.managed
      ? detail.managedReason
      : block && builderOperationText(this.credentials.locale, `panels.appBuilder.${block}`);

    const parsedEntryChoices = !detail.published && entryChoices?.kind === "entries" ? entryChoices : null;
    const openEntryOptions = canChangePolicies && parsedEntryChoices && parsedEntryChoices.entries.length > 0
      ? parsedEntryChoices.entries.map(entry => ({
          value: entry.id,
          label: entry.label,
          description: entry.path,
          disabled: false,
          disabledReason: null,
        }))
      : null;

    const fields: PanelFormField[] = [
      {
        path: "/appId",
        label: "appId",
        required: true,
        readOnly: true,
        valueSchema: jsonSchema(builderPublishFieldsSchema.shape.appId),
        control: { kind: "hidden" },
      },
      ...(!detail.published
        ? [{
            path: "/name",
            label: this.text("name"),
            required: true,
            readOnly: false,
            valueSchema: jsonSchema(workspaceNameSchema.shape.name),
            control: { kind: "text" as const },
          }]
        : []),
      {
        path: "/icon",
        label: this.text("icon"),
        required: true,
        readOnly: false,
        valueSchema: { type: "string" },
        control: { kind: "application-icon" },
      },
      {
        path: "/commit",
        label: this.text("commit"),
        required: false,
        readOnly: false,
        ...(!detail.published && { refreshOnChange: true }),
        valueSchema: jsonSchema(builderPublishFieldsSchema.shape.commit),
        control: { kind: "select", options, clearable: true, placeholder: this.text("latestCommit") },
      },
      ...(openEntryOptions
        ? [{
            path: "/initialOpenEntryIds",
            label: this.text("openEntries"),
            help: this.text("openEntriesHelp"),
            required: false,
            readOnly: false,
            valueSchema: jsonSchema(z.array(z.string().min(1))),
            control: {
              kind: "select" as const,
              multiple: true,
              presentation: "checkbox" as const,
              options: openEntryOptions,
            },
          }]
        : []),
    ];

    const draftValues = values ? { ...values } : {};
    delete draftValues.appId;
    if (detail.published) {
      delete draftValues.name;
      delete draftValues.initialOpenEntryIds;
    }
    if (!options.some(opt => opt.value === draftValues.commit && !opt.disabled)) delete draftValues.commit;

    let initialOpenEntryIds: string[] | undefined;
    let pinnedCommit: string | undefined;
    if (parsedEntryChoices) {
      if (draftValues.commit === undefined && options.some(opt => opt.value === parsedEntryChoices.commit && !opt.disabled)) {
        pinnedCommit = parsedEntryChoices.commit;
      }
      if (openEntryOptions) {
        const validIds = new Set(openEntryOptions.map(opt => opt.value));
        const supplied = changedField === "/commit" ? undefined : draftValues.initialOpenEntryIds;
        if (Array.isArray(supplied)) {
          initialOpenEntryIds = supplied.filter((id): id is string => typeof id === "string" && validIds.has(id));
        } else {
          initialOpenEntryIds = (parsedEntryChoices.initialOpenEntryIds ?? []).filter(id => validIds.has(id));
        }
      } else {
        initialOpenEntryIds = [];
      }
      delete draftValues.initialOpenEntryIds;
    } else {
      delete draftValues.initialOpenEntryIds;
    }

    const errors: PanelFormDescription["errors"] = !detail.published && entryChoices?.kind === "invalid"
      ? [{ field: "/commit", code: "invalid_format", message: entryChoices.reason }]
      : [];

    return formDescription(
      blocked ? fields.map(field => ({ ...field, readOnly: true, readOnlyReason: blocked })) : fields,
      {
        appId: detail.appId,
        ...(!detail.published && { name: detail.name }),
        icon: detail.icon,
        ...(pinnedCommit !== undefined && { commit: pinnedCommit }),
        ...(initialOpenEntryIds !== undefined && { initialOpenEntryIds }),
        ...draftValues,
      },
      APPLICATION_PUBLISH_BUILDER_SOURCE,
      `/api/app-builder/projects/${encodeURIComponent(detail.appId)}/publish`,
      jsonSchema(builderPublishFieldsSchema),
      errors,
    );
  }
}

function builderFormValues(params: Record<string, unknown>) {
  return paramsSchema.panelFormValues.optional().parse(params.values);
}

export function sourceCommitPage(params: Record<string, unknown>) {
  const cursor = paramsSchema.cursor.optional().parse(params.cursor);
  const parsedCursor = cursor !== undefined && /^\d+$/.test(cursor) ? Number(cursor) : undefined;
  const requestedSize = paramsSchema.size.optional().parse(params.size);
  return workspacePageSchema.parse({
    offset: parsedCursor ?? params.offset,
    limit: requestedSize ?? params.limit,
  });
}

const builderCreateFormRead = localReadRegistration(APPLICATION, "builderCreateForm", {
  read(owner, _ranges, facts, credentials, _key, params) {
    requireAppBuilderNavigation(applicationCatalogSchema.parse(facts));
    return new ApplicationBuilderReadAdapter(owner, credentials).presentBuilderCreateForm(params.values as PanelFormValues | undefined);
  },
}, () => APPLICATION_NAVIGATION_READ);

export const applicationBuilderPanelDataReadRegistrations: RegisteredDataReadRegistration[] = [
  {
    ...builderCreateFormRead,
    plan: context => builderCreateFormRead.plan({ ...context, params: { values: builderFormValues(context.params) } }),
  },
  ownerReadRegistration(APPLICATION, "builderProjects", ({ owner, credentials, params }) => {
    const search = paramsSchema.keyword.optional().parse(params.search);
    const adapter = new ApplicationBuilderReadAdapter(owner, credentials);
    return {
      call: { type: APPLICATION, name: "builderProjects", parameters: search === undefined ? {} : { search } },
      async present(payload: unknown) {
        const projects = await mergeBuilderProjects(owner, credentials.locale, builderProjectRowsSchema.parse(payload), search);
        return adapter.presentBuilderProjects(projects);
      },
    };
  }),
  ownerReadRegistration(APPLICATION, "builderSessions", async ({ owner, credentials, selection, params }) => {
    const project = await prepareBuilderProjectMetadataRead(owner, selection.primaryKey!);
    const adapter = new ApplicationBuilderReadAdapter(owner, credentials);
    return {
      call: project.call,
      async present(payload: unknown) {
        const page = await adapter.presentBuilderSessions(project.present(payload).project, params);
        return withReadDirective(page, { sourceObjectTypes: [AGENT_SESSION] });
      },
    };
  }),
  ownerReadRegistration(APPLICATION, "builderMetaForm", async ({ owner, credentials, selection, params }) => {
    const project = await prepareBuilderProjectMetadataRead(owner, selection.primaryKey!);
    const values = builderFormValues(params);
    const adapter = new ApplicationBuilderReadAdapter(owner, credentials);
    return {
      call: project.call,
      async present(payload: unknown) {
        const context = project.present(payload);
        const detail = await readBuilderProjectStatus(context, credentials.locale);
        return adapter.presentBuilderMetaForm(context.appId, detail, values);
      },
    };
  }),
  ownerFactsRegistration(APPLICATION, "builderProject", async ({ owner, credentials, selection, params }) => {
    const viewerSession = paramsSchema.agentSessionId.nullish().parse(params.session) ?? null;
    const project = await prepareBuilderProjectFacts(owner, selection.primaryKey!, { live: true });
    const adapter = new ApplicationBuilderReadAdapter(owner, credentials);
    return {
      facts: project.facts,
      async present(_viewer, results) {
        const context = await project.context(results);
        const detail = await readBuilderProjectDetail(owner.domainId, context, credentials.locale);
        return adapter.presentBuilderProject(detail, await readOtherActiveRunCount(owner, detail, viewerSession));
      },
    };
  }),
  ownerFactsRegistration(APPLICATION, "builderPublishForm", async ({ owner, credentials, params }) => {
    const appId = builderPublishFieldsSchema.shape.appId.parse(params.appId);
    const project = await prepareBuilderProjectFacts(owner, appId, { live: true });
    const { values, changedField } = formParams(params);
    const adapter = new ApplicationBuilderReadAdapter(owner, credentials);
    const facts = [...project.facts];
    const policyChangeIndex = project.catalogueIndex === undefined
      ? facts.push({
          call: {
            type: "internal:ManagementOperation",
            name: "availability",
            parameters: { operationIds: [POLICY_CHANGE_PERMISSION] },
          },
        }) - 1
      : undefined;
    return {
      facts,
      async present(_viewer, results) {
        const context = await project.context(results);
        const detail = await readBuilderProjectDetail(owner.domainId, context, credentials.locale);
        const { items } = await readBuilderCommitPage(context, 0, 50);
        const selectedCommit = typeof values?.commit === "string"
          && items.some(item => item.id === values.commit && item.parentIds.length > 0)
          ? values.commit
          : detail.headCommit;
        const canChangePolicies = policyChangeIndex !== undefined
          && policyChangeAvailabilitySchema.parse(readyPayload(results[policyChangeIndex]!).payload)[POLICY_CHANGE_PERMISSION].allowed;
        const entryChoices = !detail.published && detail.materialized
          ? await readBuilderCommitEntryChoices(context, selectedCommit, credentials.locale)
          : null;
        return adapter.presentBuilderPublishForm(detail, items, values, entryChoices, changedField, canChangePolicies);
      },
    };
  }),
];
