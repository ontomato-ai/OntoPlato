import { defineComponent, h, nextTick, provide, ref } from "vue";
import { flushPromises, mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";
import { definePanel } from "@ontomato/contracts/panel-manifest";
import { panelContextKey, type PanelContext } from "../core/context";
import type { DirectPanelMount } from "../core/direct-mount";
import { directMountKey } from "../core/direct-projection";
import { isTopLevelRefusal } from "../core/operation-dispatch";
import { useOperationAvailabilityMap, usePanelOperation } from "../core/panel-operation";

describe("isTopLevelRefusal", () => {
  it("matches code-bearing top-level refusals without field/detail errors", () => {
    expect(isTopLevelRefusal({ kind: "refusal", code: "MANAGEMENT_FORBIDDEN", message: "Forbidden" })).toBe(true);
    expect(
      isTopLevelRefusal({ kind: "refusal", code: "CONFLICT", message: "Conflict", details: { id: "u-1" } }),
    ).toBe(true);
    expect(isTopLevelRefusal({ code: "ROLE_RESERVED", fields: {}, details: [] })).toBe(true);
  });

  it("rejects non-refusals, missing codes, and field-level refusals", () => {
    expect(isTopLevelRefusal(null)).toBe(false);
    expect(isTopLevelRefusal(undefined)).toBe(false);
    expect(isTopLevelRefusal({ kind: "success", code: "OK" })).toBe(false);
    expect(isTopLevelRefusal({ kind: "failure", code: "INTERNAL_ERROR" })).toBe(false);
    expect(isTopLevelRefusal({ kind: "batch", code: "BATCH" })).toBe(false);
    expect(isTopLevelRefusal({ kind: "refusal", code: "" })).toBe(false);
    expect(isTopLevelRefusal({ kind: "refusal", code: "INVALID", errors: [{ field: "/name", message: "Required" }] })).toBe(false);
    expect(isTopLevelRefusal({ kind: "refusal", code: "INVALID", fields: { "/name": "Required" } })).toBe(false);
    expect(isTopLevelRefusal({ kind: "refusal", code: "INVALID", details: [{ field: "/name" }] })).toBe(false);
  });
});

describe("useOperationAvailabilityMap and usePanelOperation.unavailableReason", () => {
  it("observes unmounted member unavailability reactively through directMount", async () => {
    const opsState = ref<Record<string, unknown>>({
      status: "ready",
      value: {
        save: {
          handlerRef: "platform:User.save",
          label: "Save",
          kind: "form.save",
          effect: "write",
          batch: false,
          target: { source: "draft", slot: "assignRolesForm" },
          inputSchema: { type: "object", properties: {} },
          resultSchema: { type: "object" },
          unavailable: { code: "MANAGEMENT_FORBIDDEN", reason: "  需要成员管理更改权限。 " },
        },
      },
    });
    const manifest = definePanel({
      state: {},
      members: {
        assignRolesForm: { target: { projectionId: "proj-assign" } },
      },
    });
    const fakePanel = {
      manifest,
      instance: {
        manifest,
        operationIdOf: (member: string, name: string) => `${member}.${name}`,
        operations: ref([]),
        projections: ref([]),
        state: { values: ref({}) },
        forms: { handle: () => null },
      },
    } as unknown as PanelContext;
    const fakeDirectMount = {
      instance: {
        projectionVersion: () => 1,
        memberContext: async () => ({
          operations: opsState,
          projection: { operations: {} },
          inputs: ref({}),
        }),
      },
    } as unknown as DirectPanelMount;

    let observedMap!: ReturnType<typeof useOperationAvailabilityMap>;
    let observedOp!: ReturnType<typeof usePanelOperation>;

    const Harness = defineComponent({
      setup() {
        provide(panelContextKey, fakePanel);
        provide(directMountKey, fakeDirectMount);
        return () => h(Child);
      },
    });
    const Child = defineComponent({
      setup() {
        observedMap = useOperationAvailabilityMap(["assignRolesForm.save"]);
        observedOp = usePanelOperation("assignRolesForm", "save", { entry: false });
        return () => h("div");
      },
    });

    const wrapper = mount(Harness);
    await flushPromises();
    await nextTick();

    expect(observedMap.value["assignRolesForm.save"]).toBe("需要成员管理更改权限。");
    expect(observedOp.unavailableReason.value).toBe("需要成员管理更改权限。");

    opsState.value = { status: "ready", value: {} };
    await nextTick();

    expect(observedMap.value["assignRolesForm.save"]).toBeUndefined();
    expect(observedOp.unavailableReason.value).toBeUndefined();

    wrapper.unmount();
  });
});
