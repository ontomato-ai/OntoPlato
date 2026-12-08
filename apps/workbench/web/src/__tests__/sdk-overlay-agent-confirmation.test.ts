import { afterEach, describe, expect, it, vi } from "vitest";
import { createApp, defineComponent, h, nextTick, provide, ref } from "vue";
import { createPanelInstance, PanelOperationDeferred } from "../../../../../packages/apps-sdk/src/panel/instance";
import ElementPlus from "element-plus";
import { SdkDrawer } from "../../../../../packages/apps-sdk/src/ui/SdkDrawer";
import { panelContextKey, type PanelContext } from "../../../../../packages/apps-sdk/src/panel/context";

afterEach(() => {
  document.body.innerHTML = "";
});

describe("SdkOverlay agent action confirmations", () => {
  it("drops the blocking modal layer while a conversation confirmation is pending", async () => {
    const pendingCount = ref(0);
    const overlayRoot = document.createElement("div");
    document.body.append(overlayRoot);
    const panelContext = {
      instance: { pendingActionConfirmationCount: pendingCount },
      overlayRoot,
    } as unknown as PanelContext;

    const Root = defineComponent({
      setup() {
        provide(panelContextKey, panelContext);
        return () => h(SdkDrawer, { modelValue: true, title: "Publish" }, { default: () => h("form") });
      },
    });
    const container = document.createElement("div");
    document.body.append(container);
    const app = createApp(Root);
    app.use(ElementPlus).mount(container);

    await nextTick();
    await nextTick();
    expect(overlayRoot.querySelector(".el-overlay")).not.toBeNull();

    pendingCount.value = 1;
    await nextTick();
    await nextTick();
    expect(overlayRoot.querySelector(".el-overlay")).toBeNull();

    pendingCount.value = 0;
    await nextTick();
    await nextTick();
    expect(overlayRoot.querySelector(".el-overlay")).not.toBeNull();
    app.unmount();
  });

  it("cancels a pending confirmation when its mounted action entry disappears", async () => {
    const instance = createPanelInstance({ state: {}, members: {} } as never, {
      pageKey: "test",
      url: () => "/test",
      label: () => "Test",
      readProjection: async () => { throw new Error("unused"); },
      text: (key: string) => key,
      operations: {} as never,
      confirmOperation: async () => { throw new Error("unused"); },
    });
    let valid = true;
    const cancel = vi.fn(async () => undefined);
    const confirmation = {
      intentId: crypto.randomUUID(),
      questionId: crypto.randomUUID(),
      operationId: "op",
      label: "Publish",
      isStillValid: () => valid ? { ok: true as const } : { ok: false as const, reason: "stale" as const, message: "closed" },
      dispatch: async () => ({ ok: false as const, intentId: "intent", reason: "not_dispatched" as const, message: "unused" }),
      cancel,
    };
    const unregister = instance.registerActionHandler("op", async () => ({ ok: true as const, confirmation }));
    const outcome = await instance.executeAction({
      operation: "op",
      agentRun: { sessionId: crypto.randomUUID(), runId: crypto.randomUUID(), toolCallId: "call" },
    });
    expect(outcome).toMatchObject({ ok: true, kind: "awaiting_confirmation" });
    expect(instance.pendingActionConfirmationCount.value).toBe(1);

    valid = false;
    unregister();
    await vi.waitFor(() => expect(instance.pendingActionConfirmationCount.value).toBe(0));
    expect(cancel).toHaveBeenCalledWith(expect.objectContaining({ code: "ACTION_CONFIRMATION_STALE" }));
  });

  it("cancels a deferred prepared write through its conversation question", async () => {
    const intentId = crypto.randomUUID();
    const questionId = crypto.randomUUID();
    const cancelIntent = vi.fn(async () => undefined);
    const cancelQuestion = vi.fn(async () => undefined);
    const instance = createPanelInstance({ state: {}, members: {} } as never, {
      pageKey: "test",
      url: () => "/test",
      label: () => "Test",
      readProjection: async () => { throw new Error("unused"); },
      text: (key: string) => key,
      operations: {
        prepare: async () => ({
          intentId, operationId: "op", label: "Publish", confirmation: { kind: "none" }, autoMode: false, questionId,
        }),
        cancel: cancelIntent,
        cancelLocalConfirmation: cancelQuestion,
      } as never,
      confirmOperation: async () => { throw new Error("unused"); },
    });
    const agentRun = { sessionId: crypto.randomUUID(), runId: crypto.randomUUID(), toolCallId: "call" };
    const evaluated = {
      ok: true as const,
      instanceId: "entry",
      operationId: "op",
      target: null,
      payload: {},
    };

    const deferred = await instance.writeOperation(
      "op",
      { call: { target: null, input: {} } },
      { agentContext: { agentRun }, evaluateSubmission: () => evaluated },
    ).then(
      () => { throw new Error("Expected deferred confirmation"); },
      (reason) => reason,
    );

    expect(deferred).toBeInstanceOf(PanelOperationDeferred);
    const reason = { code: "ACTION_CONFIRMATION_STALE", message: "The publish form was closed." };
    await (deferred as PanelOperationDeferred).cancelNow(reason);
    expect(cancelQuestion).toHaveBeenCalledWith(questionId, reason);
    expect(cancelIntent).not.toHaveBeenCalled();
  });

  it("closes the conversation question when validation fails immediately after prepare", async () => {
    const intentId = crypto.randomUUID();
    const questionId = crypto.randomUUID();
    const cancelIntent = vi.fn(async () => undefined);
    const cancelQuestion = vi.fn(async () => undefined);
    const instance = createPanelInstance({ state: {}, members: {} } as never, {
      pageKey: "test",
      url: () => "/test",
      label: () => "Test",
      readProjection: async () => { throw new Error("unused"); },
      text: (key: string) => key,
      operations: {
        prepare: async () => ({
          intentId, operationId: "op", label: "Publish", confirmation: { kind: "none" }, autoMode: false, questionId,
        }),
        cancel: cancelIntent,
        cancelLocalConfirmation: cancelQuestion,
      } as never,
      confirmOperation: async () => { throw new Error("unused"); },
    });
    const agentRun = { sessionId: crypto.randomUUID(), runId: crypto.randomUUID(), toolCallId: "call" };
    let evaluations = 0;

    await expect(instance.writeOperation(
      "op",
      { call: { target: null, input: {} } },
      {
        agentContext: { agentRun },
        evaluateSubmission: () => {
          evaluations += 1;
          return evaluations === 1
            ? { ok: true as const, instanceId: "entry", operationId: "op", target: null, payload: {} }
            : { ok: false as const, message: "The publish form was closed." };
        },
      },
    )).rejects.toMatchObject({ name: "PanelSubmissionStaleError", intentId });

    expect(cancelQuestion).toHaveBeenCalledWith(questionId, expect.objectContaining({ code: "ACTION_CONFIRMATION_STALE" }));
    expect(cancelIntent).not.toHaveBeenCalled();
  });
});
