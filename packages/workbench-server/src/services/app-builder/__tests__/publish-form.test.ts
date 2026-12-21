import { readFileSync } from "node:fs";
import { builtinPanelFile } from "@ontomato/builtin-panels";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { z } from "zod";
import { APPLICATION, APPLICATION_IMPORT_PACKAGE, APPLICATION_PUBLISH_BUILDER_SOURCE } from "@ontomato/contracts/platform-object-types";
import { supportedLocales } from "../../../i18n";
import { BackendResponseError } from "../../../utils/backend-client";
import { HttpError } from "../../../utils/errors";
import type { BuilderProjectDetail } from "../project-service";

const mocks = vi.hoisted(() => ({
  publishApplicationBuilderSource: vi.fn(),
  getBuilderProjectStatus: vi.fn(),
  assertAppBuilderAccess: vi.fn(),
}));

vi.mock("../access", () => ({
  assertAppBuilderAccess: mocks.assertAppBuilderAccess,
}));

vi.mock("../sdk", () => ({
  readCurrentAppSdkRelease: async () => ({ manifest: { version: "1.1", executionContext: 1, hostTransport: 1, messageBridge: 1 } }),
}));

vi.mock("../project-service", async original => ({
  ...await original<typeof import("../project-service")>(),
  publishApplicationBuilderSource: mocks.publishApplicationBuilderSource,
  getBuilderProjectStatus: mocks.getBuilderProjectStatus,
}));

const { ApplicationBuilderReadAdapter } = await import("../application-panel-reads");
const { panelServerOperation } = await import("../../product-panels/server-operations");

const owner = { domainId: "tenant-1", userId: "user-1" };
const credentials = { token: "tok", locale: "zh-CN" };
const commitA = "a".repeat(40);
const commitB = "b".repeat(40);

function makeDetail(overrides: Partial<BuilderProjectDetail> = {}): BuilderProjectDetail {
  return {
    appId: "app-demo",
    name: "Demo App",
    names: { en: "Demo App", "zh-CN": "示例应用" },
    descriptions: {},
    icon: "box",
    published: false,
    workspaceId: "11111111-1111-4111-8111-111111111111",
    busy: false,
    activeRunCount: 0,
    updatedAt: "2026-12-03T00:00:00Z",
    canEditEntries: true,
    sourceKind: "panel",
    materialized: true,
    headCommit: commitB,
    openPath: null,
    managePath: null,
    drift: { hasDrift: false, items: [] },
    conflictFiles: [],
    hasConflicts: false,
    previewEntries: [],
    foreignPanelIds: [],
    foreignProjectionIds: [],
    currentReleaseId: null,
    ...overrides,
  };
}

function publishOperation() {
  const op = panelServerOperation(APPLICATION_PUBLISH_BUILDER_SOURCE);
  if (op.kind !== "form.save") throw new Error("Missing publishBuilderSource operation");
  return op;
}

const host = {
  initiator: { owner, credentials },
  executor: { owner, credentials },
  locale: credentials.locale,
  request: vi.fn(),
  requestWorkbench: vi.fn(),
};

beforeEach(() => {
  vi.clearAllMocks();
});

describe("app-builder publish create form", () => {
  it("prefills draft first-publish fields with hidden appId and publishes unchanged draft values", async () => {
    const adapter = new ApplicationBuilderReadAdapter(owner, credentials);
    const detail = makeDetail({ published: false });
    const commits = [
      { id: commitB, parentIds: [commitA], message: "Build main panel", createdAt: "2026-12-03T00:01:00Z" },
      { id: commitA, parentIds: [], message: "Initial scaffold", createdAt: "2026-12-03T00:00:00Z" },
    ];

    const form = adapter.presentBuilderPublishForm(detail, commits);
    expect(form.fields.map(field => [field.path, field.control.kind])).toEqual([
      ["/appId", "hidden"],
      ["/name", "text"],
      ["/icon", "application-icon"],
      ["/commit", "select"],
    ]);
    expect(form.fields.at(-1)).toMatchObject({
      required: false, control: { kind: "select", clearable: true, placeholder: "最新内容" },
    });
    expect(form.values).toEqual({
      appId: "app-demo",
      name: "Demo App",
      icon: "box",
    });

    const releaseId = "22222222-2222-4222-8222-222222222222";
    mocks.publishApplicationBuilderSource.mockResolvedValueOnce({
      appId: "app-demo",
      releaseId,
      commit: commitB,
    });

    const op = publishOperation();
    expect(op.create).toBe(true);
    expect(op.targetSchema.parse({ kind: "draft" })).toEqual({ kind: "draft" });

    const outcome = await op.execute(host as never, { kind: "draft" }, { values: form.values, submittedFields: [] }, "test-intent");
    expect(mocks.publishApplicationBuilderSource).toHaveBeenCalledWith(owner, credentials, "app-demo", {
      name: "Demo App",
      icon: "box",
    });
    expect(outcome).toMatchObject({
      kind: "success",
      data: { appId: "app-demo", releaseId, commit: commitB },
      affected: { objects: [{ objectType: APPLICATION, primaryKey: "app-demo" }], objectTypes: [APPLICATION] },
    });
  });

  it("hides /name and strips stale draft name for published apps with a single commit, and republishes unchanged values", async () => {
    const adapter = new ApplicationBuilderReadAdapter(owner, credentials);
    const detail = makeDetail({ published: true, headCommit: commitB });
    const commits = [
      { id: commitB, parentIds: [commitA], message: "Single publishable commit", createdAt: "2026-12-03T00:01:00Z" },
    ];

    const form = adapter.presentBuilderPublishForm(detail, commits, {
      appId: "tampered-app",
      name: "Stale pre-publish name",
      icon: "box",
      commit: commitB,
    });
    expect(form.fields.map(field => field.path)).toEqual(["/appId", "/icon", "/commit"]);
    expect(form.values).toEqual({
      appId: "app-demo",
      icon: "box",
      commit: commitB,
    });
    expect(form.values).not.toHaveProperty("name");

    const releaseId = "33333333-3333-4333-8333-333333333333";
    mocks.publishApplicationBuilderSource.mockResolvedValueOnce({
      appId: "app-demo",
      releaseId,
      commit: commitB,
    });

    const outcome = await publishOperation().execute(host as never, { kind: "draft" }, { values: form.values, submittedFields: [] }, "test-intent");
    expect(mocks.publishApplicationBuilderSource).toHaveBeenCalledWith(owner, credentials, "app-demo", {
      icon: "box",
      commit: commitB,
    });
    expect(outcome).toMatchObject({ kind: "success", data: { appId: "app-demo", releaseId, commit: commitB } });
  });

  it("returns the localized publish block refusal when a draft has no initialized source yet or hits drift", async () => {
    mocks.publishApplicationBuilderSource.mockRejectedValueOnce(
      new HttpError(409, "No source repository exists to publish", "SOURCE_NOT_MATERIALIZED"),
    );
    const outcome = await publishOperation().execute(host as never, { kind: "draft" }, {
      values: { appId: "app-demo", name: "Demo App", icon: "box", commit: null },
      submittedFields: [],
    }, "test-intent");
    expect(outcome).toEqual({
      kind: "refusal",
      code: "SOURCE_NOT_MATERIALIZED",
      message: "该应用尚未初始化源码仓库。",
    });

    mocks.publishApplicationBuilderSource.mockRejectedValueOnce(
      new HttpError(409, "Live drift detected", "APPLICATION_SOURCE_DRIFT"),
    );
    const driftOutcome = await publishOperation().execute(host as never, { kind: "draft" }, {
      values: { appId: "app-demo", icon: "box", commit: commitB },
      submittedFields: [],
    }, "test-intent");
    expect(driftOutcome).toEqual({
      kind: "refusal",
      code: "APPLICATION_SOURCE_DRIFT",
      message: "线上应用定义已在应用构建之外发生变动，请先从当前定义同步进源后再发布或回滚。",
    });

    const englishCommitMsg = "This commit has no publishable application files.";
    for (const locale of supportedLocales()) {
      mocks.publishApplicationBuilderSource.mockRejectedValueOnce(
        new HttpError(400, "This commit has no publishable application files", "COMMIT_NOT_PUBLISHABLE"),
      );
      const localeHost = {
        ...host,
        initiator: { owner, credentials: { ...credentials, locale } },
        executor: { owner, credentials: { ...credentials, locale } },
        locale,
      };
      const emptyCommitOutcome = await publishOperation().execute(localeHost as never, { kind: "draft" }, {
        values: { appId: "app-demo", name: "Demo App", icon: "box", commit: commitB },
        submittedFields: [],
      }, "test-intent");
      expect(emptyCommitOutcome.kind).toBe("refusal");
      if (emptyCommitOutcome.kind === "refusal") {
        expect(emptyCommitOutcome.code).toBe("COMMIT_NOT_PUBLISHABLE");
        expect(emptyCommitOutcome.message.trim()).toBeTruthy();
        expect(emptyCommitOutcome.message).not.toBe("panels.appBuilder.commitNotPublishable");
        if (locale === "en") expect(emptyCommitOutcome.message).toBe(englishCommitMsg);
        else if (locale === "zh-CN") expect(emptyCommitOutcome.message).toBe("此提交没有可发布的应用文件。");
        else expect(emptyCommitOutcome.message).not.toBe(englishCommitMsg);
      }
    }

    const adapter = new ApplicationBuilderReadAdapter(owner, credentials);
    const refreshed = adapter.presentBuilderPublishForm(
      makeDetail({ published: true, headCommit: commitB }),
      [{ id: commitB, parentIds: [commitA], message: "Publishable commit", createdAt: "2026-12-03T00:01:00Z" }],
      { appId: "app-demo", icon: "box", commit: null },
    );
    expect(refreshed.values).not.toHaveProperty("commit");
  });

  it("keeps a downstream ZodError a system failure while returning form field errors for invalid input", async () => {
    const downstreamError = new z.ZodError([{
      code: z.ZodIssueCode.custom,
      path: ["releaseId"],
      message: "release id must be a UUID",
    }]);
    mocks.publishApplicationBuilderSource.mockRejectedValueOnce(downstreamError);

    await expect(publishOperation().execute(host as never, { kind: "draft" }, {
      values: { appId: "app-demo", name: "Demo App", icon: "box", commit: commitB },
      submittedFields: [],
    }, "test-intent")).rejects.toBe(downstreamError);

    const invalidInput = await publishOperation().execute(host as never, { kind: "draft" }, {
      values: { appId: "app-demo", name: "", icon: "box", commit: commitB },
      submittedFields: [],
    }, "test-intent");
    expect(invalidInput).toMatchObject({
      kind: "refusal",
      code: "INVALID_REQUEST",
      errors: [{ field: "/name", code: "required" }],
    });
  });

  it("leaves the form open while conversations run, keeps a chosen commit, and publishes without run ownership", async () => {
    const adapter = new ApplicationBuilderReadAdapter(owner, credentials);
    const commits = [{ id: commitB, parentIds: [commitA], message: "Build main panel", createdAt: "2026-12-03T00:01:00Z" }];
    const busy = makeDetail({ published: true, busy: true, activeRunCount: 2 });
    const form = adapter.presentBuilderPublishForm(busy, commits, { appId: "app-demo", icon: "box", commit: commitB });
    expect(form.fields.some(field => field.readOnly && field.path !== "/appId")).toBe(false);
    expect(form.values.commit).toBe(commitB);

    mocks.publishApplicationBuilderSource.mockResolvedValueOnce({
      appId: "app-demo", releaseId: "66666666-6666-4666-8666-666666666666", commit: commitB,
    });
    await publishOperation().execute(host as never, { kind: "draft" }, { values: { appId: "app-demo", icon: "box" }, submittedFields: [] }, "test-intent");
    expect(mocks.publishApplicationBuilderSource).toHaveBeenCalledWith(owner, credentials, "app-demo", { icon: "box" });
  });

  it("preserves Tier-2 localized Java publish refusals and demotes unlocalized backend prose into Tier-3 collapsible detail", async () => {
    const localizedBackendError = new BackendResponseError(
      400,
      JSON.stringify({
        code: "APPLICATION_PAGE_KEY_CONFLICT",
        message: "页面标识“main”在当前数据域中已被其他应用占用，请改用其他页面标识。",
        params: { pageKey: "main" },
        correlationId: "corr-pub-2",
      }),
    );
    mocks.publishApplicationBuilderSource.mockRejectedValueOnce(localizedBackendError);
    const tier2 = await publishOperation().execute(host as never, { kind: "draft" }, {
      values: { appId: "app-demo", name: "Demo App", icon: "box", commit: commitB },
      submittedFields: [],
    }, "test-intent");
    expect(tier2).toEqual({
      kind: "refusal",
      code: "APPLICATION_PAGE_KEY_CONFLICT",
      message: "页面标识“main”在当前数据域中已被其他应用占用，请改用其他页面标识。",
      error: localizedBackendError.problem,
    });

    const rawBackendError = new BackendResponseError(
      400,
      JSON.stringify({ success: false, code: 400, msg: "Panel use page keys must be unique in the domain", params: { pageKey: "main" } }),
      new Headers({ "x-correlation-id": "corr-pub-3" }),
    );
    mocks.publishApplicationBuilderSource.mockRejectedValueOnce(rawBackendError);
    const tier3 = await publishOperation().execute(host as never, { kind: "draft" }, {
      values: { appId: "app-demo", name: "Demo App", icon: "box", commit: commitB },
      submittedFields: [],
    }, "test-intent");
    expect(tier3).toMatchObject({
      kind: "refusal",
      code: "PUBLISH_REFUSED",
      message: "请求失败，请稍后重试。",
      error: {
        code: "PUBLISH_REFUSED",
        correlationId: "corr-pub-3",
        params: { pageKey: "main" },
        detail: "Panel use page keys must be unique in the domain",
      },
    });
    if (tier3.kind === "refusal") {
      expect(tier3.message).not.toContain("Panel use page keys");
      expect(tier3.error?.message).toBeUndefined();
    }
  });

  it.each(["Forbidden", "<html>Private publish diagnostic</html>"])("keeps structured denial below the localized App Builder publish title for %s", async message => {
    const params = { operation: "applications.save", operationLabel: "Save applications" };
    const problem = { code: "MANAGEMENT_FORBIDDEN", message, params };
    mocks.publishApplicationBuilderSource.mockRejectedValueOnce(new BackendResponseError(
      403, JSON.stringify(problem), new Headers({ "x-correlation-id": "corr-publish-forbidden" }),
    ));

    const receipt = await publishOperation().execute(host as never, { kind: "draft" }, {
      values: { appId: "app-demo", name: "Demo App", icon: "box", commit: commitB },
      submittedFields: [],
    }, "test-intent");
    expect(receipt).toEqual({
      kind: "refusal",
      code: problem.code,
      message: "请求失败，请稍后重试。",
      error: { code: problem.code, params, correlationId: "corr-publish-forbidden" },
    });
    expect(JSON.stringify(receipt)).not.toContain(message);
  });

  it("keeps a safe localized MANAGEMENT_FORBIDDEN publish message alongside structured permission params", async () => {
    const params = { operation: "applications.save", operationLabel: "保存应用" };
    const problem = { code: "MANAGEMENT_FORBIDDEN", message: "当前账号没有保存应用的权限。", params };
    mocks.publishApplicationBuilderSource.mockRejectedValueOnce(new BackendResponseError(
      403, JSON.stringify(problem), new Headers({ "x-correlation-id": "corr-publish-localized" }),
    ));

    const receipt = await publishOperation().execute(host as never, { kind: "draft" }, {
      values: { appId: "app-demo", name: "Demo App", icon: "box", commit: commitB },
      submittedFields: [],
    }, "test-intent");
    expect(receipt).toEqual({
      kind: "refusal",
      code: problem.code,
      message: problem.message,
      error: { ...problem, correlationId: "corr-publish-localized" },
    });
  });

  it("no longer exposes the retired builder package import handler", () => {
    expect(() => panelServerOperation(APPLICATION_IMPORT_PACKAGE)).toThrow();
  });

  it("declares publishForm in app-builder panel.json as a create form with localized Publish labels across all locales", () => {
    const panelPath = builtinPanelFile("app-builder", "panel.json");
    const panel = JSON.parse(readFileSync(panelPath, "utf8")) as {
      manifest: { members: Record<string, Record<string, unknown>> };
      content: { messages: Record<string, Record<string, string>> };
    };
    const publishForm = panel.manifest.members.publishForm;
    expect(publishForm).toMatchObject({
      component: "ObjectForm",
      type: APPLICATION,
      data: {
        createForm: {
          read: "builderPublishForm",
          params: {
            appId: { state: "app", field: "primaryKey" },
          },
        },
      },
      operation: APPLICATION_PUBLISH_BUILDER_SOURCE,
      config: { actions: "footer", submitLabel: "action.publish" },
    });

    const historyItems = (panel.manifest.members.sourceCommits?.config as {
      rowActions?: { items?: Array<{ id?: string }> } } | undefined)?.rowActions?.items ?? [];
    expect(historyItems.some(item => item.id === "publishCommit")).toBe(false);

    expect(publishForm).not.toHaveProperty("target");
    expect(publishForm.data).not.toHaveProperty("form");

    const locales = Object.keys(panel.content.messages);
    expect(locales.length).toBeGreaterThanOrEqual(8);
    for (const locale of locales) {
      expect(panel.content.messages[locale]?.["action.publish"]?.trim()).toBeTruthy();
    }
    expect(panel.content.messages.en["action.publish"]).toBe("Publish");
    expect(panel.content.messages["zh-CN"]["action.publish"]).toBe("发布");
  });

  it("shares the exact same owner-described publishForm and operation in ontology application-detail across all 8 locales", () => {
    const panelPath = builtinPanelFile("application-detail", "panel.json");
    const panel = JSON.parse(readFileSync(panelPath, "utf8")) as {
      manifest: { members: Record<string, Record<string, unknown>> };
      content: { messages: Record<string, Record<string, string>> };
    };
    const publishForm = panel.manifest.members.publishForm;
    expect(publishForm).toMatchObject({
      component: "ObjectForm",
      type: APPLICATION,
      data: {
        createForm: {
          read: "builderPublishForm",
          params: {
            appId: { state: "selected", field: "primaryKey" },
          },
        },
      },
      operation: APPLICATION_PUBLISH_BUILDER_SOURCE,
      config: { actions: "footer", submitLabel: "action.publish" },
    });
    expect(publishForm).not.toHaveProperty("target");
    expect(publishForm.data).not.toHaveProperty("form");

    for (const locale of supportedLocales()) {
      expect(panel.content.messages[locale]?.["action.publish"]?.trim()).toBeTruthy();
      expect(panel.content.messages[locale]?.["publish.title"]?.trim()).toBeTruthy();
    }
    expect(panel.content.messages.en["action.publish"]).toBe("Publish");
    expect(panel.content.messages["zh-CN"]["action.publish"]).toBe("发布");
  });

  it("blocks market-managed applications in the publish form ahead of notMaterialized and preserves MARKET_INSTALLATION_MANAGED refusals", async () => {
    const adapter = new ApplicationBuilderReadAdapter(owner, credentials);
    const managedReason = "此应用或产品由市场管理。请先在应用广场中将它转为本地维护，再进行编辑。";
    const managedDetail = makeDetail({
      published: true,
      materialized: false,
      managed: true,
      managedReason,
    });
    const form = adapter.presentBuilderPublishForm(managedDetail, []);
    expect(form.fields.every(field => field.readOnly && field.readOnlyReason === managedReason)).toBe(true);

    const managedError = new BackendResponseError(
      409,
      JSON.stringify({ code: "MARKET_INSTALLATION_MANAGED", message: managedReason }),
    );
    mocks.publishApplicationBuilderSource.mockRejectedValueOnce(managedError);
    const outcome = await publishOperation().execute(host as never, { kind: "draft" }, {
      values: { appId: "app-demo", icon: "box" },
      submittedFields: [],
    }, "test-intent");
    expect(outcome).toEqual({
      kind: "refusal",
      code: "MARKET_INSTALLATION_MANAGED",
      message: managedReason,
    });
  });

  it("offers /initialOpenEntryIds choices for unpublished drafts, resets them on commit change, and passes them through on publish", async () => {
    const adapter = new ApplicationBuilderReadAdapter(owner, credentials);
    const detail = makeDetail({ published: false });
    const commits = [
      { id: commitB, parentIds: [commitA], message: "Add detail entry", createdAt: "2026-12-03T00:01:00Z" },
      { id: commitA, parentIds: [], message: "Initial scaffold", createdAt: "2026-12-03T00:00:00Z" },
    ];
    const entryChoices = {
      kind: "entries" as const,
      commit: commitB,
      entries: [
        { id: "main", label: "主页面", path: "/applications/app-demo/main" },
        { id: "detail", label: "详情", path: "/applications/app-demo/detail" },
      ],
      initialOpenEntryIds: ["main"],
    };

    const form = adapter.presentBuilderPublishForm(detail, commits, undefined, entryChoices, null, true);
    expect(form.fields.map(field => [field.path, field.control.kind])).toEqual([
      ["/appId", "hidden"],
      ["/name", "text"],
      ["/icon", "application-icon"],
      ["/commit", "select"],
      ["/initialOpenEntryIds", "select"],
    ]);
    expect(form.fields.find(f => f.path === "/commit")).toMatchObject({ refreshOnChange: true });
    expect(form.fields.find(f => f.path === "/initialOpenEntryIds")).toMatchObject({
      required: false,
      control: {
        kind: "select",
        multiple: true,
        presentation: "checkbox",
        options: [
          { value: "main", label: "主页面", description: "/applications/app-demo/main", disabled: false, disabledReason: null },
          { value: "detail", label: "详情", description: "/applications/app-demo/detail", disabled: false, disabledReason: null },
        ],
      },
    });
    expect(form.values.commit).toBe(commitB);
    expect(form.values.initialOpenEntryIds).toEqual(["main"]);

    const zeroEntryForm = adapter.presentBuilderPublishForm(detail, commits, undefined, {
      kind: "entries",
      commit: commitB,
      entries: [],
    }, null, true);
    expect(zeroEntryForm.fields.some(f => f.path === "/initialOpenEntryIds")).toBe(false);
    expect(zeroEntryForm.values.commit).toBe(commitB);
    expect(zeroEntryForm.values.initialOpenEntryIds).toEqual([]);

    const invalidForm = adapter.presentBuilderPublishForm(detail, commits, undefined, {
      kind: "invalid",
      reason: "应用源码定义不完整或不符合格式要求。",
    });
    expect(invalidForm.errors).toEqual([{
      field: "/commit",
      code: "invalid_format",
      message: "应用源码定义不完整或不符合格式要求。",
    }]);

    const afterCommitSwitch = adapter.presentBuilderPublishForm(
      detail,
      commits,
      { appId: "app-demo", name: "Demo App", icon: "box", commit: commitB, initialOpenEntryIds: ["main", "detail"] },
      entryChoices,
      "/commit",
      true,
    );
    expect(afterCommitSwitch.values.initialOpenEntryIds).toEqual(["main"]);

    const restrictedForm = adapter.presentBuilderPublishForm(
      detail,
      commits,
      { appId: "app-demo", name: "Demo App", icon: "box", commit: commitB, initialOpenEntryIds: ["main", "detail"] },
      entryChoices,
      null,
      false,
    );
    expect(restrictedForm.fields.some(f => f.path === "/initialOpenEntryIds")).toBe(false);
    expect(restrictedForm.values.initialOpenEntryIds).toEqual([]);

    const releaseId = "77777777-7777-4777-8777-777777777777";
    mocks.publishApplicationBuilderSource.mockResolvedValueOnce({
      appId: "app-demo",
      releaseId,
      commit: commitB,
    });
    const outcome = await publishOperation().execute(host as never, { kind: "draft" }, {
      values: { appId: "app-demo", name: "Demo App", icon: "box", commit: commitB, initialOpenEntryIds: ["main", "detail"] },
      submittedFields: [],
    }, "test-intent");
    expect(mocks.publishApplicationBuilderSource).toHaveBeenCalledWith(owner, credentials, "app-demo", {
      name: "Demo App",
      icon: "box",
      commit: commitB,
      initialOpenEntryIds: ["main", "detail"],
    });
    expect(outcome).toMatchObject({ kind: "success", data: { appId: "app-demo", releaseId, commit: commitB } });

    const publishedForm = adapter.presentBuilderPublishForm(
      makeDetail({ published: true }),
      commits,
      { appId: "app-demo", icon: "box", initialOpenEntryIds: ["main"] },
      entryChoices,
    );
    expect(publishedForm.fields.some(f => f.path === "/initialOpenEntryIds")).toBe(false);
    expect(publishedForm.values).not.toHaveProperty("initialOpenEntryIds");
  });

  it("enforces localWrite in prepareCall before checking materialization so managed apps refuse with MARKET_INSTALLATION_MANAGED", async () => {
    const managedReason = "此应用或产品由市场管理。请先在应用广场中将它转为本地维护，再进行编辑。";
    mocks.getBuilderProjectStatus.mockRejectedValueOnce(
      new HttpError(409, managedReason, "MARKET_INSTALLATION_MANAGED"),
    );
    const op = publishOperation();
    await expect(op.prepareCall!(host as never, {
      target: { kind: "draft" },
      input: { values: { appId: "app-managed", icon: "box" }, submittedFields: [] },
    }, { agentRun: { runId: "run-1", sessionId: "session-1", toolCallId: "tc-1" } })).rejects.toMatchObject({
      status: 409,
      code: "MARKET_INSTALLATION_MANAGED",
      message: managedReason,
    });
    expect(mocks.getBuilderProjectStatus).toHaveBeenCalledWith(owner, credentials, "app-managed", { localWrite: true });
  });
});
