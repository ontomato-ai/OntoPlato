import { mount } from "@vue/test-utils";
import { expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import PlatformTooltips from "../PlatformTooltips.vue";

const Tooltip = defineComponent({
  props: { visible: Boolean },
  setup(props, { slots }) {
    return () => props.visible ? h("div", { role: "tooltip" }, slots.content?.()) : null;
  },
});

it("replaces a dynamically inserted native hint and exposes it on keyboard focus", async () => {
  const root = document.createElement("div");
  document.body.append(root);
  const wrapper = mount(PlatformTooltips, { attachTo: root, global: { stubs: { ElTooltip: Tooltip } } });
  const button = document.createElement("button");
  button.title = "Download report";
  root.append(button);
  try {
    await vi.waitFor(() => expect(button.hasAttribute("title")).toBe(false));
    expect(button.getAttribute("aria-label")).toBe("Download report");
    button.dispatchEvent(new FocusEvent("focusin", { bubbles: true }));
    await vi.waitFor(() => expect(wrapper.get('[role="tooltip"]').text()).toBe("Download report"), { timeout: 1500 });
    expect(button.getAttribute("aria-describedby")).toBe("ontoplato-platform-tooltip");
    button.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await vi.waitFor(() => expect(wrapper.find('[role="tooltip"]').exists()).toBe(false));
    expect(button.hasAttribute("aria-describedby")).toBe(false);
  } finally {
    wrapper.unmount();
    root.remove();
  }
});
