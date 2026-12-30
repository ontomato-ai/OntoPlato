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

it.each([
  { name: "visible full label", scrollWidth: 90, hidden: false, hint: null },
  { name: "truncated label", scrollWidth: 130, hidden: false, hint: "Ontology Manager" },
  { name: "collapsed label", scrollWidth: 90, hidden: true, hint: "Ontology Manager" },
])("shows the full name only when needed for a $name", async ({ scrollWidth, hidden, hint }) => {
  vi.useFakeTimers();
  const root = document.createElement("div");
  document.body.append(root);
  const wrapper = mount(PlatformTooltips, { attachTo: root, global: { stubs: { ElTooltip: Tooltip } } });
  const row = document.createElement("button");
  row.dataset.tooltip = "Ontology Manager";
  row.dataset.tooltipOverflow = ".rail-label";
  const label = document.createElement("span");
  label.className = "rail-label";
  if (hidden) label.setAttribute("aria-hidden", "true");
  Object.defineProperties(label, { clientWidth: { value: 100 }, scrollWidth: { value: scrollWidth } });
  row.append(label);
  root.append(row);
  try {
    row.dispatchEvent(new PointerEvent("pointerover", { bubbles: true, pointerType: "mouse" }));
    await vi.runAllTimersAsync();
    expect(root.querySelector('[role="tooltip"]')?.textContent ?? null).toBe(hint);
  } finally {
    wrapper.unmount();
    root.remove();
    vi.useRealTimers();
  }
});
