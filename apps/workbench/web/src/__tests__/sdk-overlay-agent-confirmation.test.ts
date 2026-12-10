import { afterEach, describe, expect, it, vi } from "vitest";
import { createApp, h, nextTick, provide, ref } from "vue";
import { createI18n } from "vue-i18n";
import ElementPlus from "element-plus";
import publicEn from "@ontomato/platform-core/locales/en";
import type { DirectPanelManifest } from "@ontomato/contracts/panel-manifest";
import type { DirectProjection } from "@ontomato/contracts/product-panels";
import type { ProductPanelReadResponse } from "@ontomato/contracts/panel-host";
import type { PanelHumanOperationPreparation } from "@ontomato/contracts/panel-agent";
import { APPLICATION, APPLICATION_PUBLISH_BUILDER_SOURCE } from "@ontomato/contracts/platform-object-types";
import { displayQuestions, shellQuestions } from "../../../../../packages/agent-shell-ui/src/context";
import { useConversationDisplay } from "../../../../../packages/agent-shell-ui/src/conversation-display";
import { createDirectPanelInstance, type PanelMemberReadRequest } from "../../../../../packages/apps-sdk/src/panel/direct";
import { panelContextKey, type PanelContext } from "../../../../../packages/apps-sdk/src/panel/context";
import PanelMember from "../../../../../packages/apps-sdk/src/panel/PanelMember.vue";
import { createPanelText } from "../../../../../packages/apps-sdk/src/panel/text";
import { SdkDrawer } from "../../../../../packages/apps-sdk/src/ui/SdkDrawer";
import { noOperations } from "./panel-frame";

const AGENT_RUN = {
  sessionId: "11111111-1111-4111-8111-111111111111",
  runId: "22222222-2222-4222-8222-222222222222",
  toolCallId: "tool-call-publish-1",
};

const baseRecord = {
  domainId: "d",
  ownerId: "o",
  revision: 1,
  createdAt: "",
  updatedAt: "",
  editable: false,
  visibility: "domain" as const,
  description: "",
};

const ready = (value: unknown): ProductPanelReadResponse => ({ status: "ready", value: value as never });

const publishProjection: DirectProjection = {
  ...baseRecord,
  id: "proj-publish",
  name: "Publish Form",
  componentId: "@ontomato/sdk:ObjectForm",
  inputs: {
    values: { kind: "json" },
    changedField: { kind: "scalar", type: "string" },
  },
  outputs: {},
  config: {},
  data: {
    createForm: {
      source: { type: { kind: "PlatformObjectType", id: APPLICATION } },
      read: "builderCreateForm",
      params: { values: { input: "values" }, changedField: { input: "changedField" } },
    },
  },
  operations: {
    save: { operation: { kind: "PlatformOperation", id: APPLICATION_PUBLISH_BUILDER_SOURCE } },
  },
};

const publishDescriptor = {
  kind: "form.save" as const,
  handlerRef: APPLICATION_PUBLISH_BUILDER_SOURCE,
  label: "发布",
  effect: "write" as const,
  target: { source: "draft" as const, slot: "createForm" },
  inputSchema: {},
  resultSchema: {},
  batch: false,
};

function mountPublishDrawerHarness() {
  const manifest: DirectPanelManifest = {
    state: {},
    members: {
      publishForm: { target: { projectionId: "proj-publish" }, inputs: {} },
    },
  };

  let intentSeq = 0;
  const cancel = vi.fn(async () => undefined);
  const prepare = vi.fn(async (operationId: string): Promise<PanelHumanOperationPreparation> => {
    intentSeq += 1;
    return {
      intentId: `5f0c1a2e-6a0b-4f8e-9a51-0c6f3e2b1d0${intentSeq}`,
      operationId,
      label: "发布",
      confirmation: { kind: "none" },
      autoMode: false,
      questionId: `aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa${intentSeq}`,
    };
  });
  const confirmOperation = vi.fn(async (preparation: PanelHumanOperationPreparation) => ({
    decision: "confirm" as const,
    response: {
      kind: "dispatched" as const,
      intentId: preparation.intentId,
      outcome: {
        kind: "success" as const,
        data: { appId: "app-demo", commit: "a".repeat(40) },
      },
    },
  }));

  const drawerOpen = ref(true);
  const reloadKey = ref(0);
  const formAppId = ref("app-demo");
  const overlayHost = document.createElement("div");
  document.body.append(overlayHost);

  const instance = createDirectPanelInstance(manifest, {
    readComponentPackage: noOperations.readComponentPackage,
    pageKey: "app-builder",
    url: () => "/app-builder",
    label: () => "App Builder",
    text: createPanelText({}, ref("en"), "en"),
    operations: { ...noOperations.operations, prepare, cancel },
    confirmOperation,
    expandPageComposer: noOperations.expandPageComposer,
    navigate: noOperations.navigate,
    nested: noOperations.nested,
    overlayRoot: overlayHost,
    readProjection: async () => publishProjection,
    read: async (request: PanelMemberReadRequest) => {
      if (request.operations) return ready({ save: publishDescriptor });
      const values = (request.inputs.values as Record<string, unknown> | undefined) ?? {
        appId: formAppId.value,
        name: "Demo App",
        icon: "box",
      };
      return ready({
        fields: [
          { path: "/appId", label: "appId", control: { kind: "hidden" }, valueSchema: {}, required: true, readOnly: true },
          { path: "/name", label: "Name", control: { kind: "text" }, valueSchema: {}, required: true, readOnly: false },
          { path: "/icon", label: "Icon", control: { kind: "text" }, valueSchema: {}, required: true, readOnly: false },
        ],
        values,
        errors: [],
        revision: 1,
        save: { method: "POST", path: "/publish", bodySchema: {} },
      });
    },
  });

  const mountEl = document.createElement("div");
  document.body.append(mountEl);

  const app = createApp({
    setup() {
      provide(panelContextKey, {
        instance,
        overlayRoot: overlayHost,
      } as unknown as PanelContext);
      return () => h(
        SdkDrawer,
        {
          modelValue: drawerOpen.value,
          "onUpdate:modelValue": (v: boolean) => { drawerOpen.value = v; },
          title: "Publish",
          destroyOnClose: true,
        },
        {
          default: () => drawerOpen.value
            ? h(PanelMember, { key: `publish-${reloadKey.value}`, instance, member: "publishForm" })
            : null,
        },
      );
    },
  });
  app.use(ElementPlus);
  app.use(createI18n({ legacy: false, locale: "en", messages: { en: publicEn } }));
  app.mount(mountEl);

  const cleanup = () => {
    app.unmount();
    mountEl.remove();
    overlayHost.remove();
  };

  return { instance, drawerOpen, reloadKey, formAppId, overlayHost, prepare, cancel, confirmOperation, cleanup };
}

let cleanups: (() => void)[] = [];
afterEach(() => {
  for (const fn of cleanups) fn();
  cleanups = [];
});

async function waitForForm(instance: ReturnType<typeof mountPublishDrawerHarness>["instance"]) {
  await vi.waitFor(() => {
    expect(instance.forms.snapshot("publishForm")).not.toBeNull();
  });
}

describe("SdkOverlay + self-contained agent page confirmation", () => {
  it("drops the blocking modal overlay while a page action confirmation is pending, keeps it alive across form rebuild/drawer close, and restores modal after settlement", async () => {
    const h = mountPublishDrawerHarness();
    cleanups.push(h.cleanup);
    await waitForForm(h.instance);

    // Before confirmation: drawer renders blocking .el-overlay mask.
    expect(h.overlayHost.querySelector(".el-overlay")).not.toBeNull();
    expect(h.overlayHost.querySelector(".el-modal-drawer.is-penetrable")).toBeNull();

    const outcome = await h.instance.executeAction({
      operation: "publishForm.save",
      agentRun: AGENT_RUN,
    });
    if (!outcome.ok || outcome.kind !== "awaiting_confirmation") {
      throw new Error(`expected awaiting_confirmation, got: ${JSON.stringify(outcome)}`);
    }

    await nextTick();
    // While confirmation is pending: blocking .el-overlay is dropped and drawer container is click-through (.is-penetrable).
    expect(h.instance.pendingActionConfirmationCount.value).toBe(1);
    expect(h.overlayHost.querySelector(".el-overlay")).toBeNull();
    expect(h.overlayHost.querySelector(".el-modal-drawer.is-penetrable")).not.toBeNull();

    // Post-round auto-commit triggers form rebuild (:key increment) — must NOT cancel or drop confirmation!
    h.reloadKey.value += 1;
    await nextTick();
    await waitForForm(h.instance);
    expect(h.cancel).not.toHaveBeenCalled();
    expect(h.instance.pendingActionConfirmationCount.value).toBe(1);
    expect(outcome.confirmation.hasLiveValueChanged?.()).toBe(false);

    // Closing the drawer also must NOT cancel confirmation; frozen intent remains ready to execute.
    h.drawerOpen.value = false;
    await nextTick();
    expect(h.cancel).not.toHaveBeenCalled();
    expect(h.instance.pendingActionConfirmationCount.value).toBe(1);
    expect(outcome.confirmation.isEntryMounted?.()).toBe(false);
    expect(outcome.confirmation.hasLiveValueChanged?.()).toBe(false);

    // Reopening drawer still has non-blocking overlay until confirmation is released.
    h.drawerOpen.value = true;
    await nextTick();
    expect(h.overlayHost.querySelector(".el-overlay")).toBeNull();

    // Settling/releasing restores pending count to 0 and restores modal overlay.
    outcome.confirmation.release?.();
    await nextTick();
    expect(h.instance.pendingActionConfirmationCount.value).toBe(0);
    expect(h.overlayHost.querySelector(".el-overlay")).not.toBeNull();
  });

  it("detects live edits on both the original open form and a rebuilt open form and refuses both versions via PAGE_VALUES_CHANGED without waking the agent", async () => {
    const h = mountPublishDrawerHarness();
    cleanups.push(h.cleanup);
    await waitForForm(h.instance);

    const display = useConversationDisplay({
      features: () => [{ id: "app-builder", label: "App Builder", icon: "pages", availability: "page", withConversation: true }],
      resolve: (address) => ({ featureId: "app-builder", address, instance: address }),
      context: (page, reported) => ({ label: page.address, url: page.address, selection: [], ...reported }),
      leave: { leaves: () => false, confirm: async () => true },
      serialize: async () => true,
    });
    await display.present({
      type: "presentation",
      toolCallId: "open-1",
      sessionId: AGENT_RUN.sessionId,
      runId: AGENT_RUN.runId,
      target: {
        kind: "page",
        address: "/app-builder",
      },
    });
    const unregister = display.registerPageController("/app-builder", {
      applyState() {},
      executeAction: (req) => h.instance.executeAction(req),
    });

    // 1. Original mounted form: agent proposes publish, user edits /name, then clicks Execute in chat.
    const awaiting1 = await display.present({
      type: "presentation",
      toolCallId: "tc-1",
      sessionId: AGENT_RUN.sessionId,
      runId: AGENT_RUN.runId,
      target: {
        kind: "page_action",
        operation: "publishForm.save",
      },
    });
    expect(awaiting1).toMatchObject({ status: "awaiting_confirmation" });
    const q1 = (awaiting1 as { questionId: string }).questionId;

    const nameInput1 = h.overlayHost.querySelector<HTMLInputElement>('[data-field="/name"] input')!;
    nameInput1.value = "User Renamed App";
    nameInput1.dispatchEvent(new Event("input"));
    await nextTick();

    const baseAnswer = vi.fn(async () => true);
    const onSettled = vi.fn();
    const dispatchPendingQuestionIntent = vi.fn();
    const cancelPendingQuestionIntent = vi.fn(async () => ({
      kind: "settled-notice" as const,
      stale: true,
      code: "PAGE_VALUES_CHANGED",
      message: "页面上的值已改过，请在页面上提交，或者让智能体按新值重新发起",
    }));
    const questions = displayQuestions(
      shellQuestions(ref([]), ref(false), baseAnswer),
      () => display,
      () => AGENT_RUN.sessionId,
      {
        read: vi.fn(async () => true),
        write: vi.fn(async () => true),
        dispatchPendingQuestionIntent,
        cancelPendingQuestionIntent,
      },
      { onSettled },
    );

    expect(await questions.answer(q1, "执行这项操作", 1)).toBe(true);
    expect(h.confirmOperation).not.toHaveBeenCalled();
    expect(dispatchPendingQuestionIntent).not.toHaveBeenCalled();
    expect(cancelPendingQuestionIntent).toHaveBeenCalledWith(q1, expect.objectContaining({ code: "PAGE_VALUES_CHANGED" }));
    expect(baseAnswer).not.toHaveBeenCalled();
    expect(onSettled).toHaveBeenCalledTimes(1);
    expect(h.instance.pendingActionConfirmationCount.value).toBe(0);

    // 2. Rebuilt form (post-round publishFormReloadKey += 1) then user edits /name -> STILL detected as PAGE_VALUES_CHANGED!
    h.reloadKey.value += 1;
    await nextTick();
    await waitForForm(h.instance);
    cancelPendingQuestionIntent.mockClear();
    onSettled.mockClear();

    const awaiting2 = await display.present({
      type: "presentation",
      toolCallId: "tc-2",
      sessionId: AGENT_RUN.sessionId,
      runId: AGENT_RUN.runId,
      target: {
        kind: "page_action",
        operation: "publishForm.save",
      },
    });
    expect(awaiting2).toMatchObject({ status: "awaiting_confirmation" });
    const q2 = (awaiting2 as { questionId: string }).questionId;

    // Simulate post-round rebuild of publishForm while drawer stays open.
    h.reloadKey.value += 1;
    await nextTick();
    await waitForForm(h.instance);

    // User edits /name on the rebuilt form.
    const nameInput2 = h.overlayHost.querySelector<HTMLInputElement>('[data-field="/name"] input')!;
    nameInput2.value = "Edited After Reload";
    nameInput2.dispatchEvent(new Event("input"));
    await nextTick();

    expect(await questions.answer(q2, "执行这项操作", 1)).toBe(true);
    expect(h.confirmOperation).not.toHaveBeenCalled();
    expect(dispatchPendingQuestionIntent).not.toHaveBeenCalled();
    expect(cancelPendingQuestionIntent).toHaveBeenCalledWith(q2, expect.objectContaining({ code: "PAGE_VALUES_CHANGED" }));
    expect(baseAnswer).not.toHaveBeenCalled();
    expect(h.instance.pendingActionConfirmationCount.value).toBe(0);

    unregister();
  });
});
