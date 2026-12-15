import { afterEach, expect, it, vi } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import ElementPlus from "element-plus";
import GovernancePanel from "../GovernancePanel.vue";
let wrapper: ReturnType<typeof mount>;
afterEach(() => wrapper?.unmount());
it("resolves feedback through its governed Action and refreshes the queue", async () => {
  let resolved = false;
  const request = vi.fn(async (path: string, body?: any) => {
    if (path.startsWith('/health')) return { metrics: {}, issues: [], gaps: [] };
    if (path.startsWith('/records')) return [{ id: 'feedback', comment: 'Check the source', state: resolved ? 'resolved' : 'proposed' }];
    expect(path).toBe('/actions/review-feedback');
    expect(body).toEqual({ id: 'feedback', space_id: 'space', state: 'resolved' });
    resolved = true;
    return {};
  });
  wrapper = mount(GovernancePanel, { props: { spaceId: 'space', request }, global: { plugins: [createI18n({ legacy:false,locale:'en',messages:{} }),ElementPlus] } });
  await flushPromises();
  await wrapper.find('#tab-feedback').trigger('click');
  await flushPromises();
  await wrapper.find('.governance-table button').trigger('click');
  await flushPromises();
  expect(resolved).toBe(true);
  expect(wrapper.find('.governance-table button').exists()).toBe(false);
});

it("keeps nonzero object coverage visible instead of rounding it down to zero", async () => {
  const request = vi.fn(async (path: string) => path.startsWith('/object-coverage')
    ? [{ className: 'Organization', label: 'Organization', covered: 2, total: 519 }, { className: 'Employee', label: 'Employee', covered: 8, total: 6670 }]
    : path.startsWith('/health') ? { metrics: {}, issues: [], gaps: [] } : []);
  wrapper = mount(GovernancePanel, { props: { spaceId: 'space', request }, global: { plugins: [createI18n({ legacy: false, locale: 'en', messages: {} }), ElementPlus] } });
  await flushPromises(); await wrapper.find('#tab-coverage').trigger('click'); await flushPromises();
  const table = wrapper.get('.governance-table');
  expect(table.text()).toContain('0.39%'); expect(table.text()).toContain('0.12%');
});
