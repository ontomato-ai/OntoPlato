import { readFileSync } from "node:fs";
import path from "node:path";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { APPLICATION, APPLICATION_PUBLISH_BUILDER_SOURCE } from "@ontomato/contracts/platform-object-types";
import { supportedLocales } from "../../../i18n";
import { HttpError } from "../../../utils/errors";
import type { BuilderProjectDetail } from "../project-service";

const mocks = vi.hoisted(() => ({
  publishApplicationBuilderSource: vi.fn(),
  storedIntent: vi.fn(),
}));

vi.mock("../project-service", async original => ({
  ...await original<typeof import("../project-service")>(),
  publishApplicationBuilderSource: mocks.publishApplicationBuilderSource,
}));
vi.mock("../../product-panels/operation-store", () => ({ panelOperationStore: { get: mocks.storedIntent } }));

const { ApplicationBuilderReadAdapter } = await import("../application-panel-reads");
const { applicationBuilderServerOperations } = await import("../application-panel-operations");

const owner = { domainId: "tenant-1", userId: "user-1" };
const credentials = { token: "tok", locale: "zh-CN" };
const commitA = "a".repeat(40);
const commitB = "b".repeat(40);
const intentId = "44444444-4444-4444-8444-444444444444";
const runId = "55555555-5555-4555-8555-555555555555";
const humanIntent = { kind: "current", intent: { intentId, source: { kind: "human" } } };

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
    activeRunId: null,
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
  const op = applicationBuilderServerOperations.find(entry => entry.handlerRef === APPLICATION_PUBLISH_BUILDER_SOURCE);
  if (!op) throw new Error("Missing publishBuilderSource operation");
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
  mocks.storedIntent.mockResolvedValue(humanIntent);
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

    const outcome = await op.execute(host as never, { kind: "draft" }, { values: form.values, submittedFields: [] }, intentId);
    expect(mocks.storedIntent).toHaveBeenCalledWith(owner, intentId);
    expect(mocks.publishApplicationBuilderSource).toHaveBeenCalledWith(owner, credentials, "app-demo", {
      name: "Demo App",
      icon: "box",
    }, undefined);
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

    const outcome = await publishOperation().execute(host as never, { kind: "draft" }, { values: form.values, submittedFields: [] }, intentId);
    expect(mocks.publishApplicationBuilderSource).toHaveBeenCalledWith(owner, credentials, "app-demo", {
      icon: "box",
      commit: commitB,
    }, undefined);
    expect(outcome).toMatchObject({ kind: "success", data: { appId: "app-demo", releaseId, commit: commitB } });
  });

  it("returns the localized publish block refusal when a draft has no initialized source yet or hits drift", async () => {
    mocks.publishApplicationBuilderSource.mockRejectedValueOnce(
      new HttpError(409, "No source repository exists to publish", "SOURCE_NOT_MATERIALIZED"),
    );
    const outcome = await publishOperation().execute(host as never, { kind: "draft" }, {
      values: { appId: "app-demo", name: "Demo App", icon: "box", commit: null },
      submittedFields: [],
    }, intentId);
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
    }, intentId);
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
      }, intentId);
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

  it("leaves the form open while a conversation runs, keeps a chosen commit, and passes an agent page's run", async () => {
    const adapter = new ApplicationBuilderReadAdapter(owner, credentials);
    const commits = [{ id: commitB, parentIds: [commitA], message: "Build main panel", createdAt: "2026-12-03T00:01:00Z" }];
    const busy = makeDetail({ published: true, busy: true, activeRunId: runId });
    const form = adapter.presentBuilderPublishForm(busy, commits, { appId: "app-demo", icon: "box", commit: commitB });
    expect(form.fields.some(field => field.readOnly && field.path !== "/appId")).toBe(false);
    expect(form.values.commit).toBe(commitB);

    mocks.storedIntent.mockResolvedValueOnce({ kind: "current", intent: { intentId, source: { kind: "agent-page", runId } } });
    mocks.publishApplicationBuilderSource.mockResolvedValueOnce({
      appId: "app-demo", releaseId: "66666666-6666-4666-8666-666666666666", commit: commitB,
    });
    await publishOperation().execute(host as never, { kind: "draft" }, { values: { appId: "app-demo", icon: "box" }, submittedFields: [] }, intentId);
    expect(mocks.publishApplicationBuilderSource).toHaveBeenCalledWith(owner, credentials, "app-demo", { icon: "box" }, runId);

    mocks.publishApplicationBuilderSource.mockRejectedValueOnce(
      new HttpError(409, "A conversation is currently modifying this application", "WORKSPACE_BUSY"),
    );
    expect(await publishOperation().execute(host as never, { kind: "draft" }, {
      values: { appId: "app-demo", icon: "box" }, submittedFields: [],
    }, intentId)).toEqual({ kind: "refusal", code: "WORKSPACE_BUSY", message: "该应用有正在执行中的对话。" });
  });

  it("declares publishForm in app-builder panel.json as a create form with localized Publish labels across all locales", () => {
    const panelPath = path.resolve(process.cwd(), "../workbench-ui/resources/builtin-panels/app-builder/panel.json");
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
});
