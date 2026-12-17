/* eslint-disable vue/one-component-per-file -- package loading tests define small host fixtures */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { createApp, h, nextTick, ref, type Component } from "vue";
import { createI18n } from "vue-i18n";
import publicEn from "@ontomato/platform-core/locales/en";
import { clearAuth, setToken } from "@ontomato/platform-auth";
import type { DirectPanelManifest } from "@ontomato/contracts/panel-manifest";
import type { DirectProjection } from "@ontomato/contracts/product-panels";
import type { ComponentPackageResponse, ResolvedDomainPackage } from "@ontomato/contracts/component-packages";
import { createDirectPanelInstance } from "@ontomato/panel-runtime/core/direct";
import PanelMember from "@ontomato/panel-runtime/core/PanelMember.vue";
import { createPanelText } from "@ontomato/panel-runtime/core/text";
import { packageComponent, packageComponents, revalidateComponentPackageReleases, type ComponentPackageReader } from "@ontomato/panel-runtime/core/component-packages";
import { componentPackageReader } from "@ontomato/panel-runtime/core/platform-requests";
import { COMPONENT_PACKAGE_ROOT_ATTR, COMPONENT_PACKAGE_SCOPE_ATTR } from "@ontomato/panel-runtime/core/component-package-scope";
import { createPanelOverlayRoot } from "@ontomato/panel-runtime";
import { panelModuleFor } from "../../../../../packages/apps-sdk/src/direct";
import { noOperations, directRun } from "./panel-frame";

/*
 * Installed component packages draw through the runtime's authenticated package reader: platform releases are read
 * from their immutable artifact root, domain releases and all their files through resolve/asset, members of one release
 * resolve together and share rewritten modules, managed resource URLs and scoped styles. A direct template member whose
 * full component ID is absent from the panel's approved map is not read at all and fails only in its own tag.
 */

const record = { domainId: "d", ownerId: "o", revision: 1, createdAt: "", updatedAt: "", editable: false, visibility: "domain" as const, description: "" };
const name = "@example/testing";
const root = "/apps-sdk/component-packages/example-testing/1.0.0-abc/";
const exampleComponent = {
  componentId: `${name}:Example`, module: name, exportName: "Example", role: "presentation", meaning: "Test component",
  data: {}, ports: { props: [], events: [], slots: [] },
};
const release: ComponentPackageResponse = {
  name, version: "1.0.0", author: "Example", digest: "a".repeat(64), artifactRoot: root,
  components: [exampleComponent] as never,
  entries: { [name]: "dist/entry.mjs", [`${name}/extra`]: "dist/extra.mjs" },
  styles: ["dist/theme.css", "dist/final.css"],
};
const files: Record<string, string> = {
  [`${root}dist/entry.mjs`]: 'export { Example } from "./chunk.mjs";',
  [`${root}dist/chunk.mjs`]: [
    'import { h, ref } from "vue";',
    'import { SdkButton, SdkDialog } from "@ontomato/sdk/ui";',
    'const { label } = await import("@example/testing/extra");',
    'export const Example = { setup: (_, { slots }) => {',
    '  const open = ref(false);',
    '  return () => [',
    '    h("p", { class: "package-example", "data-icon": new URL("./icon.svg#package-mark", import.meta.url).href }, [label, slots.default?.()]),',
    '    h("span", { class: "editor-address", "data-src": new URL("./editor/index.html", import.meta.url).href }),',
    '    h(SdkButton, { class: "open-package-dialog", onClick: () => { open.value = true; } }, () => "open"),',
    '    h(SdkDialog, { modelValue: open.value, "onUpdate:modelValue": value => { open.value = value; }, title: "Package dialog" }, () => h("span", { class: "package-dialog-copy" }, "Dialog copy")),',
    '  ];',
    '} };',
  ].join("\n"),
  [`${root}dist/extra.mjs`]: 'export const label = "From the package";',
  [`${root}dist/icon.svg`]: '<svg xmlns="http://www.w3.org/2000/svg"/>',
  [`${root}dist/theme.css`]: ".package-example { color: rgb(1, 2, 3); }",
  [`${root}dist/final.css`]: ".package-example { letter-spacing: 1px; }",
};

const cleanups: (() => void)[] = [];
let objectUrlSeq = 0;
let createdUrls: string[] = [];
let revokedUrls: string[] = [];
const createObjectUrlDescriptor = Object.getOwnPropertyDescriptor(URL, "createObjectURL");
const revokeObjectUrlDescriptor = Object.getOwnPropertyDescriptor(URL, "revokeObjectURL");

function settle(): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, 0));
}

function restoreUrlMethods(): void {
  if (createObjectUrlDescriptor) Object.defineProperty(URL, "createObjectURL", createObjectUrlDescriptor);
  else delete (URL as unknown as { createObjectURL?: unknown }).createObjectURL;
  if (revokeObjectUrlDescriptor) Object.defineProperty(URL, "revokeObjectURL", revokeObjectUrlDescriptor);
  else delete (URL as unknown as { revokeObjectURL?: unknown }).revokeObjectURL;
}

beforeEach(() => {
  objectUrlSeq = 0;
  createdUrls = [];
  revokedUrls = [];
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    value: vi.fn(() => {
      const url = `blob:component-package-${++objectUrlSeq}`;
      createdUrls.push(url);
      return url;
    }),
  });
  Object.defineProperty(URL, "revokeObjectURL", {
    configurable: true,
    value: vi.fn((url: string) => {
      revokedUrls.push(url);
    }),
  });
});

afterEach(async () => {
  for (const cleanup of cleanups.splice(0).reverse()) cleanup();
  await settle();
  document.adoptedStyleSheets = [];
  document.body.innerHTML = "";
  delete (globalThis as Record<string, unknown>).__packageUiCapture;
  delete (globalThis as Record<string, unknown>).__packageMemberCapture;
  delete (globalThis as Record<string, unknown>).__packagePropsCapture;
  delete (globalThis as Record<string, unknown>).__packageWrapperPingCount;
  clearAuth();
  vi.unstubAllGlobals();
  restoreUrlMethods();
});

function mountComponent(component: Component) {
  const element = document.createElement("div");
  document.body.append(element);
  const app = createApp({ render: () => h(component) });
  cleanups.push(() => app.unmount());
  app.mount(element);
  return { app, element };
}

function platformFetch(table: Record<string, string>) {
  return vi.fn(async (input: string | URL) => {
    const path = new URL(String(input), location.origin).pathname;
    return table[path] === undefined
      ? new Response("missing", { status: 404 })
      : new Response(table[path], { headers: { "content-type": "application/octet-stream" } });
  });
}

it("draws an installed platform package component with managed assets, scoped styles and lifecycle release", async () => {
  vi.stubGlobal("fetch", platformFetch(files));
  const resolve = vi.fn(async () => release);
  const reader: ComponentPackageReader = { resolve };
  const projection: DirectProjection = {
    ...record, id: "package-example", name: "Example", componentId: `${name}:Example`,
    inputs: {}, outputs: {}, config: {}, data: {},
  };
  const manifest: DirectPanelManifest = { state: {}, members: { example: { target: { projectionId: projection.id } } } };
  const instance = createDirectPanelInstance(manifest, {
    pageKey: "example", url: () => "/example", label: () => "Example", initial: {},
    text: createPanelText({}, ref("en"), "en"), ...noOperations,
    readProjection: async () => projection, readComponentPackage: reader,
    read: async () => ({ status: "ready", value: {} as never }),
  });
  const element = document.createElement("div");
  document.body.append(element);
  const app = createApp({ render: () => h(PanelMember, { instance, member: "example" }) });
  app.use(createI18n({ legacy: false, locale: "en", messages: { en: publicEn } }));
  const packageStyleElements = () => [...document.head.querySelectorAll<HTMLStyleElement>("style[data-component-package-style]")];
  const hostStyle = document.createElement("style");
  hostStyle.dataset.hostStyle = "";
  document.head.append(hostStyle);
  cleanups.push(() => hostStyle.remove());
  app.mount(element);

  try {
    const drawn = await vi.waitFor(() => {
      const found = element.querySelector<HTMLElement>(".package-example");
      if (!found) throw new Error("The package's component is not drawn");
      return found;
    });
    expect(drawn.textContent).toBe("From the package");
    expect(drawn.dataset.icon).toBe(new URL(`${root}dist/icon.svg#package-mark`, location.origin).href);
    expect(drawn.dataset.icon).toMatch(/#package-mark$/u);
    const editor = element.querySelector<HTMLElement>(".editor-address")!;
    expect(new URL("./assets/model.glb", editor.dataset.src).pathname).toBe(`${root}dist/editor/assets/model.glb`);
    expect(resolve).toHaveBeenCalledWith(name, [`${name}:Example`]);

    const scopeRoot = drawn.closest<HTMLElement>(`[${COMPONENT_PACKAGE_SCOPE_ATTR}]`);
    expect(scopeRoot).toBeTruthy();
    expect(packageStyleElements()).toHaveLength(2);
    const [packageStyle, finalPackageStyle] = packageStyleElements();
    expect(Boolean(packageStyle!.compareDocumentPosition(hostStyle) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
    const css = packageStyle!.textContent ?? "";
    expect(css).toContain("@scope");
    expect(css).toContain(scopeRoot!.getAttribute(COMPONENT_PACKAGE_SCOPE_ATTR)!);
    expect(css).toContain(".package-example");
    expect(finalPackageStyle!.textContent).toContain("letter-spacing");
  } finally {
    app.unmount();
  }
  await vi.waitFor(() => {
    expect(revokedUrls).toEqual(createdUrls);
    expect(packageStyleElements()).toHaveLength(0);
  });
});

it("passes declared projection props through the package wrapper and filters undeclared values", async () => {
  const propsName = "@example/props-pkg";
  const propsId = `${propsName}:List`;
  const propsRoot = "/apps-sdk/component-packages/example-props/1.0.0/";
  const prop = (propName: string) => ({ name: propName, type: "json", description: propName, required: false });
  const propsDeclaration = {
    componentId: propsId,
    module: propsName,
    exportName: "List",
    role: "presentation",
    meaning: "List",
    data: {},
    ports: {
      props: ["layout", "pageSize", "pagination", "border", "stripe", "dynamicColumns", "searchable"].map(prop),
      events: [],
      slots: [],
    },
  };
  const propsRelease: ComponentPackageResponse = {
    name: propsName,
    version: "1.0.0",
    author: "Example",
    digest: "c".repeat(64),
    artifactRoot: propsRoot,
    components: [propsDeclaration] as never,
    entries: { [propsName]: "dist/list.mjs" },
    styles: [],
  };
  vi.stubGlobal("fetch", platformFetch({
    [`${propsRoot}dist/list.mjs`]: [
      'import { h } from "vue";',
      'export const List = {',
      '  props: ["layout", "pageSize", "pagination", "border", "stripe", "dynamicColumns", "searchable"],',
      '  setup(props, { attrs }) {',
      '    globalThis.__packagePropsCapture = { props: { ...props }, attrs: { ...attrs } };',
      '    return () => h("div", {',
      '      class: "package-props",',
      '      "data-layout": props.layout,',
      '      "data-page-size": String(props.pageSize),',
      '      "data-border": String(props.border),',
      '    }, `${props.layout}|${props.pagination}|${props.pageSize}|${props.border}|${props.stripe}|${props.dynamicColumns}|${props.searchable}`);',
      '  },',
      '};',
    ].join("\n"),
  }));
  const reader: ComponentPackageReader = { resolve: async () => propsRelease };
  const projection: DirectProjection = {
    ...record,
    id: "package-props",
    name: "Package props",
    componentId: propsId,
    inputs: {},
    outputs: {},
    config: {
      layout: "table",
      pageSize: 100,
      pagination: "pages",
      border: true,
      stripe: true,
      dynamicColumns: true,
      searchable: false,
      undeclaredValue: "drop",
    },
    data: {},
  };
  const manifest: DirectPanelManifest = { state: {}, members: { example: { target: { projectionId: projection.id } } } };
  const instance = createDirectPanelInstance(manifest, {
    pageKey: "package-props",
    url: () => "/package-props",
    label: () => "Package props",
    initial: {},
    text: createPanelText({}, ref("en"), "en"),
    ...noOperations,
    readProjection: async () => projection,
    readComponentPackage: reader,
    read: async () => ({ status: "ready", value: {} as never }),
  });
  const element = document.createElement("div");
  document.body.append(element);
  const app = createApp({ render: () => h(PanelMember, { instance, member: "example" }) });
  app.use(createI18n({ legacy: false, locale: "en", messages: { en: publicEn } }));
  cleanups.push(() => app.unmount());
  app.mount(element);

  const drawn = await vi.waitFor(() => {
    const found = element.querySelector<HTMLElement>(".package-props");
    if (!found) throw new Error("The package props component is not drawn");
    return found;
  });
  expect(drawn.textContent).toBe("table|pages|100|true|true|true|false");
  expect(drawn.dataset).toMatchObject({ layout: "table", pageSize: "100", border: "true" });
  const capture = (globalThis as Record<string, unknown>).__packagePropsCapture as {
    props: Record<string, unknown>;
    attrs: Record<string, unknown>;
  };
  expect(capture.props).toMatchObject({
    layout: "table",
    pageSize: 100,
    pagination: "pages",
    border: true,
    stripe: true,
    dynamicColumns: true,
    searchable: false,
  });
  expect(capture.props.undeclaredValue).toBeUndefined();
  expect(capture.attrs.undeclaredValue).toBeUndefined();
});

it("keeps package events, slots and exposed refs transparent across the wrapper", async () => {
  const transparentName = "@example/transparent-pkg";
  const transparentId = `${transparentName}:Transparent`;
  const transparentRoot = "/apps-sdk/component-packages/example-transparent/1.0.0/";
  const transparentRelease: ComponentPackageResponse = {
    name: transparentName,
    version: "1.0.0",
    author: "Example",
    digest: "8".repeat(64),
    artifactRoot: transparentRoot,
    components: [{
      componentId: transparentId,
      module: transparentName,
      exportName: "Transparent",
      role: "presentation",
      meaning: "Transparent",
      data: {},
      ports: { props: [], events: [{ name: "probe", type: "string", description: "Probe" }], slots: [{ name: "default", type: "unknown", description: "Content" }] },
    }] as never,
    entries: { [transparentName]: "dist/entry.mjs" },
    styles: [],
  };
  vi.stubGlobal("fetch", platformFetch({
    [`${transparentRoot}dist/entry.mjs`]: [
      'import { h } from "vue";',
      'export const Transparent = {',
      '  emits: ["probe"],',
      '  setup(_, { emit, slots, expose }) {',
      '    globalThis.__packageWrapperPingCount = 0;',
      '    expose({ ping: () => { globalThis.__packageWrapperPingCount += 1; return "pong"; } });',
      '    return () => h("button", { class: "package-transparent", onClick: () => emit("probe", "payload") }, slots.default?.());',
      '  },',
      '};',
    ].join("\n"),
  }));
  const component = await packageComponent(transparentId, { resolve: async () => transparentRelease });
  const listener = vi.fn();
  const exposed = ref<Record<string, unknown> | null>(null);
  const element = document.createElement("div");
  document.body.append(element);
  const app = createApp({
    render: () => h(component, { onProbe: listener, ref: exposed }, { default: () => "transparent slot" }),
  });
  cleanups.push(() => app.unmount());
  app.mount(element);

  const trigger = await vi.waitFor(() => {
    const found = element.querySelector<HTMLElement>(".package-transparent");
    if (!found) throw new Error("The transparent package component is not drawn");
    return found;
  });
  expect(trigger.textContent).toBe("transparent slot");
  trigger.click();
  expect(listener).toHaveBeenCalledWith("payload");
  expect((exposed.value?.ping as () => string)()).toBe("pong");
  expect((globalThis as Record<string, unknown>).__packageWrapperPingCount).toBe(1);
});

it("gives component packages the live SDK UI modules and rejects direct element-plus imports", async () => {
  const { SdkButton } = await import("../../../../../packages/apps-sdk/src/ui/SdkButton");
  const { ElTag } = await import("element-plus");
  const uiName = "@example/ui-pkg";
  const uiRoot = "/apps-sdk/component-packages/example-ui/1.0.0-def/";
  const uiRelease: ComponentPackageResponse = {
    name: uiName, version: "1.0.0", author: "Example", digest: "b".repeat(64), artifactRoot: uiRoot,
    components: [
      { componentId: `${uiName}:SdkBtn`, module: `${uiName}/good`, exportName: "SdkBtn", role: "presentation", meaning: "Good", data: {}, ports: { props: [], events: [], slots: [] } },
      { componentId: `${uiName}:LegacyBtn`, module: `${uiName}/bad`, exportName: "LegacyBtn", role: "presentation", meaning: "Bad", data: {}, ports: { props: [], events: [], slots: [] } },
    ] as never,
    entries: { [`${uiName}/good`]: "dist/good.mjs", [`${uiName}/bad`]: "dist/bad.mjs" },
    styles: [],
  };
  const pkgFiles: Record<string, string> = {
    [`${uiRoot}dist/good.mjs`]: [
      'import { h } from "vue";',
      'import { SdkButton, SdkTag, vSdkLoading } from "@ontomato/sdk/ui";',
      'export const SdkBtn = { setup: () => () => { globalThis.__packageUiCapture = { button: SdkButton, tag: SdkTag, loading: vSdkLoading }; return h(SdkButton, () => "OK"); } };',
    ].join("\n"),
    [`${uiRoot}dist/bad.mjs`]: 'import { ElButton } from "element-plus"; export const LegacyBtn = ElButton;',
  };
  vi.stubGlobal("fetch", platformFetch(pkgFiles));
  const reader: ComponentPackageReader = { resolve: async () => uiRelease };

  const loaded = await packageComponent(`${uiName}:SdkBtn`, reader);
  mountComponent(loaded);
  await nextTick();
  const capture = (globalThis as Record<string, unknown>).__packageUiCapture as { button: typeof SdkButton; tag: typeof ElTag; loading: unknown };
  expect(capture.tag).toBe(ElTag);
  expect(capture.button).toBe(SdkButton);
  expect(capture.loading).toBeTruthy();

  await expect(packageComponent(`${uiName}:LegacyBtn`, reader)).rejects.toThrow(/imports 'element-plus'/u);
});

it("exposes member reads and execution to installed components and blocks bare echarts", async () => {
  const memberApi = await import("@ontomato/panel-runtime/core/member-api");
  const guardName = "@example/guard-pkg";
  const guardRoot = "/apps-sdk/component-packages/example-guard/1.0.0-ghi/";
  const guardRelease: ComponentPackageResponse = {
    name: guardName, version: "1.0.0", author: "Example", digest: "c".repeat(64), artifactRoot: guardRoot,
    components: [
      { componentId: `${guardName}:MemberReader`, module: `${guardName}/member`, exportName: "MemberReader", role: "presentation", meaning: "Reader", data: {}, ports: { props: [], events: [], slots: [] } },
      { componentId: `${guardName}:BareEcharts`, module: `${guardName}/echarts`, exportName: "BareEcharts", role: "presentation", meaning: "Bare echarts", data: {}, ports: { props: [], events: [], slots: [] } },
    ] as never,
    entries: {
      [`${guardName}/member`]: "dist/member.mjs",
      [`${guardName}/echarts`]: "dist/echarts.mjs",
    },
    styles: [],
  };
  const pkgFiles: Record<string, string> = {
    [`${guardRoot}dist/member.mjs`]: [
      'import { h } from "vue";',
      'import { useMemberData, useMemberRead, observeMemberData, useMemberOperation } from "@ontomato/sdk/panel";',
      'export const MemberReader = { setup: () => () => { globalThis.__packageMemberCapture = { useMemberData, useMemberRead, observeMemberData, useMemberOperation }; return h("output", "member-api"); } };',
    ].join("\n"),
    [`${guardRoot}dist/echarts.mjs`]: 'import * as echarts from "echarts"; export const BareEcharts = echarts;',
  };
  vi.stubGlobal("fetch", platformFetch(pkgFiles));
  const reader: ComponentPackageReader = { resolve: async () => guardRelease };

  const loaded = await packageComponent(`${guardName}:MemberReader`, reader);
  mountComponent(loaded);
  await nextTick();
  expect((globalThis as Record<string, unknown>).__packageMemberCapture).toEqual({
    useMemberData: memberApi.useMemberData,
    useMemberRead: memberApi.useMemberRead,
    observeMemberData: memberApi.observeMemberData,
    useMemberOperation: memberApi.useMemberOperation,
  });

  await expect(packageComponent(`${guardName}:BareEcharts`, reader)).rejects.toThrow(/imports 'echarts'/u);
});


it("refuses external stylesheet imports because their rules cannot be package-scoped", async () => {
  const externalName = "@example/external-css-pkg";
  const externalRelease: ComponentPackageResponse = {
    name: externalName, version: "1.0.0", author: "Example", digest: "8".repeat(64),
    artifactRoot: "/apps-sdk/component-packages/example-external-css/",
    components: [{ componentId: `${externalName}:Example`, module: externalName, exportName: "Example", role: "presentation", meaning: "External", data: {}, ports: { props: [], events: [], slots: [] } }] as never,
    entries: { [externalName]: "dist/entry.mjs" },
    styles: ["dist/theme.css"],
  };
  vi.stubGlobal("fetch", platformFetch({
    [`${externalRelease.artifactRoot}dist/entry.mjs`]: 'import { h } from "vue"; export const Example = { setup: () => () => h("p", "External") };',
    [`${externalRelease.artifactRoot}dist/theme.css`]: '@import "https://assets.example.com/global.css"; .external { color: red; }',
  }));
  await expect(packageComponent(`${externalName}:Example`, { resolve: async () => externalRelease }))
    .rejects.toThrow(/external CSS/u);
});


it("refuses a stylesheet import cycle instead of waiting on itself", async () => {
  const cyclicName = "@example/cyclic-css-pkg";
  const cyclicRelease: ComponentPackageResponse = {
    name: cyclicName, version: "1.0.0", author: "Example", digest: "9".repeat(64),
    artifactRoot: "/apps-sdk/component-packages/example-cyclic-css/",
    components: [{ componentId: `${cyclicName}:Example`, module: cyclicName, exportName: "Example", role: "presentation", meaning: "Cyclic", data: {}, ports: { props: [], events: [], slots: [] } }] as never,
    entries: { [cyclicName]: "dist/entry.mjs" },
    styles: ["dist/theme.css"],
  };
  vi.stubGlobal("fetch", platformFetch({
    [`${cyclicRelease.artifactRoot}dist/entry.mjs`]: 'import { h } from "vue"; export const Example = { setup: () => () => h("p", "Cyclic") };',
    [`${cyclicRelease.artifactRoot}dist/theme.css`]: '@import "./loop.css"; .theme { color: red; }',
    [`${cyclicRelease.artifactRoot}dist/loop.css`]: '@import "./theme.css"; .loop { color: blue; }',
  }));
  await expect(packageComponent(`${cyclicName}:Example`, { resolve: async () => cyclicRelease }))
    .rejects.toThrow(/styles in a cycle/u);
});

it("resolves domain package members in one batch and reads every file through the authenticated asset entry", async () => {
  const domainName = "@example/domain";
  const packageRef = `domain-package:${domainName}`;
  const firstId = `${packageRef}:First`;
  const secondId = `${packageRef}:Second`;
  const declaration = (local: string, member: string, exportName: string) => ({
    componentId: `${domainName}:${local}`, module: `${domainName}/${member}`, exportName,
    role: "presentation", meaning: local, data: {}, ports: { props: [], events: [], slots: [] },
  });
  const domainRelease: ResolvedDomainPackage = {
    name: domainName,
    version: "1.0.0",
    digest: "d".repeat(64),
    components: [declaration("First", "one", "First"), declaration("Second", "two", "Second")] as never,
    entries: { [`${domainName}/one`]: "dist/one.mjs", [`${domainName}/two`]: "dist/two.mjs" },
    styles: ["dist/theme.css"],
  };
  const assets: Record<string, string> = {
    "dist/one.mjs": 'import { h } from "vue"; export const First = { setup: () => () => h("p", { class: "domain-first", "data-icon": new URL("../assets/icon.svg", import.meta.url).href }, "First") };',
    "dist/two.mjs": 'import { h } from "vue"; export const Second = { setup: () => () => h("p", { class: "domain-second" }, "Second") };',
    "assets/icon.svg": '<svg xmlns="http://www.w3.org/2000/svg"/>',
    "assets/texture.png": "png",
    "dist/theme.css": '@import "./nested.css";\n.domain-first { background-image: url("../assets/texture.png"); }',
    "dist/nested.css": ".domain-second { border-color: rgb(4, 5, 6); }",
  };
  const resolveBodies: { componentIds: string[] }[] = [];
  const assetBodies: { componentId: string; digest: string; path: string }[] = [];
  const requests = {
    request: async (path: string, init: RequestInit) => {
      if (path === "/domain-component-packages/resolve") {
        const body = JSON.parse(String(init.body)) as { componentIds: string[] };
        resolveBodies.push(body);
        return Response.json({ packages: [domainRelease] });
      }
      if (path === "/domain-component-packages/asset") {
        const body = JSON.parse(String(init.body)) as { componentId: string; digest: string; path: string };
        assetBodies.push(body);
        const content = assets[body.path];
        if (content === undefined) return Response.json({ error: { message: "missing" } }, { status: 404 });
        return new Response(content, { headers: { "content-type": body.path.endsWith(".css") ? "text/css" : "application/octet-stream" } });
      }
      throw new Error(`Nothing at ${path}`);
    },
  };
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("A domain package file must not use the public artifact root"); }));

  const loaded = await packageComponents([firstId, secondId], componentPackageReader(requests));
  const first = loaded.get(firstId)!;
  const second = loaded.get(secondId)!;
  expect(first).toBeTruthy();
  expect(second).toBeTruthy();
  const element = document.createElement("div");
  document.body.append(element);
  const app = createApp({ render: () => h("div", [h(first), h(second)]) });
  cleanups.push(() => app.unmount());
  app.mount(element);

  await vi.waitFor(() => {
    expect(element.querySelector(".domain-first")?.textContent).toBe("First");
    expect(element.querySelector(".domain-second")?.textContent).toBe("Second");
  });
  expect(resolveBodies).toEqual([{ componentIds: [firstId, secondId] }]);
  const paths = assetBodies.map(({ path }) => path);
  expect(new Set(paths)).toEqual(new Set(["dist/one.mjs", "dist/two.mjs", "assets/icon.svg", "assets/texture.png", "dist/theme.css", "dist/nested.css"]));
  expect(paths.filter(path => path === "dist/theme.css")).toHaveLength(1);
  expect(paths.filter(path => path === "dist/nested.css")).toHaveLength(1);
  expect(paths.filter(path => path === "assets/icon.svg")).toHaveLength(1);
  for (const body of assetBodies) {
    expect(body.digest).toBe(domainRelease.digest);
    expect([firstId, secondId]).toContain(body.componentId);
  }
  expect(element.querySelector<HTMLElement>(".domain-first")?.dataset.icon).toMatch(/^blob:component-package-/u);
});

it("merges separately approved members of one domain digest across sequential resolutions", async () => {
  const domainName = "@example/sequential-domain";
  const packageRef = `domain-package:${domainName}`;
  const pieId = `${packageRef}:Pie`;
  const barId = `${packageRef}:Bar`;
  const declarations = {
    Pie: {
      componentId: `${domainName}:Pie`, module: `${domainName}/pie`, exportName: "Pie",
      role: "presentation", meaning: "Pie", data: {}, ports: { props: [], events: [], slots: [] },
    },
    Bar: {
      componentId: `${domainName}:Bar`, module: `${domainName}/bar`, exportName: "Bar",
      role: "presentation", meaning: "Bar", data: {}, ports: { props: [], events: [], slots: [] },
    },
  } as const;
  const entry = (member: "Pie" | "Bar") => `${domainName}/${member.toLowerCase()}`;
  const path = (member: "Pie" | "Bar") => `dist/${member.toLowerCase()}.mjs`;
  const assets: Record<string, string> = {
    [path("Pie")]: 'import { h } from "vue"; export const Pie = { setup: () => () => h("p", { class: "sequential-pie" }, "Pie") };',
    [path("Bar")]: 'import { h } from "vue"; export const Bar = { setup: () => () => h("p", { class: "sequential-bar" }, "Bar") };',
  };
  const resolveBodies: { componentIds: string[] }[] = [];
  const assetPaths: string[] = [];
  const requests = {
    request: async (requestPath: string, init: RequestInit) => {
      if (requestPath === "/domain-component-packages/resolve") {
        const body = JSON.parse(String(init.body)) as { componentIds: string[] };
        resolveBodies.push(body);
        const members = body.componentIds.map(id => id.endsWith(":Pie") ? "Pie" as const : "Bar" as const);
        return Response.json({
          packages: [{
            name: domainName,
            version: "1.0.0",
            digest: "a0".repeat(32),
            components: members.map(member => declarations[member]),
            entries: Object.fromEntries(members.map(member => [entry(member), path(member)])),
            styles: [],
          }],
        });
      }
      if (requestPath === "/domain-component-packages/asset") {
        const body = JSON.parse(String(init.body)) as { path: string };
        assetPaths.push(body.path);
        const content = assets[body.path];
        if (content === undefined) return Response.json({ error: { message: "missing" } }, { status: 404 });
        return new Response(content, { headers: { "content-type": "application/octet-stream" } });
      }
      throw new Error(`Nothing at ${requestPath}`);
    },
  };
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("A domain package file must not use the public artifact root"); }));
  const reader = componentPackageReader(requests);

  const pie = await packageComponent(pieId, reader);
  const bar = await packageComponent(barId, reader);
  expect(resolveBodies).toEqual([{ componentIds: [pieId] }, { componentIds: [barId] }]);
  expect(assetPaths).toEqual([path("Pie"), path("Bar")]);

  const pieView = mountComponent(pie);
  const barView = mountComponent(bar);
  await vi.waitFor(() => expect(pieView.element.querySelector(".sequential-pie")?.textContent).toBe("Pie"));
  await vi.waitFor(() => expect(barView.element.querySelector(".sequential-bar")?.textContent).toBe("Bar"));
});

it("merges entries from every oversized domain resolve chunk", async () => {
  const domainName = "@example/chunked-domain";
  const packageRef = `domain-package:${domainName}`;
  const ids = Array.from({ length: 201 }, (_, index) => `${packageRef}:Member${String(index).padStart(3, "0")}`);
  const moduleOf = (index: number) => `${domainName}/member-${index}`;
  const pathOf = (index: number) => `dist/member-${index}.mjs`;
  const resolveBodies: { componentIds: string[] }[] = [];
  const requests = {
    request: async (requestPath: string, init: RequestInit) => {
      if (requestPath !== "/domain-component-packages/resolve") throw new Error(`Nothing at ${requestPath}`);
      const body = JSON.parse(String(init.body)) as { componentIds: string[] };
      resolveBodies.push(body);
      const indexes = body.componentIds.map(id => Number(/Member(\d+)$/u.exec(id)?.[1]));
      return Response.json({
        packages: [{
          name: domainName,
          version: "1.0.0",
          digest: "b0".repeat(32),
          components: indexes.map(index => ({
            componentId: `${domainName}:Member${String(index).padStart(3, "0")}`,
            module: moduleOf(index),
            exportName: "Member",
            role: "presentation",
            meaning: `Member ${index}`,
            data: {},
            ports: { props: [], events: [], slots: [] },
          })),
          entries: Object.fromEntries(indexes.map(index => [moduleOf(index), pathOf(index)])),
          styles: [],
        }],
      });
    },
  };

  const resolved = await componentPackageReader(requests).resolve(packageRef, ids);
  expect(resolveBodies.map(({ componentIds }) => componentIds.length)).toEqual([200, 1]);
  expect(resolved.components).toHaveLength(201);
  expect(resolved.entries[moduleOf(0)]).toBe(pathOf(0));
  expect(resolved.entries[moduleOf(200)]).toBe(pathOf(200));
});

it("shows only an unapproved template tag as unavailable without reading its component", async () => {
  const element = document.createElement("div");
  document.body.append(element);
  let disposePanel: (() => void) | undefined;
  const module = panelModuleFor({
    mounted: mount => { disposePanel = mount.dispose; },
    element,
    template: "<div><missing-card /><span class=\"rest\">rest of page</span></div>",
    install: (app) => { app.use(createI18n({ legacy: false, locale: "en", messages: { en: publicEn } })); },
    manifest: { state: {}, members: {}, components: { "missing-card": "domain-component:missing" } },
    panelDomainComponents: {},
    loadDomainComponent: async () => { throw new Error("The unapproved component must not load"); },
    run: directRun({ pageKey: "missing", url: () => "/missing", label: () => "Missing", initial: {} }),
    requests: { request: async () => { throw new Error("The unapproved component must not be read"); } },
    use: null,
    read: async () => ({ status: "ready", value: {} as never }),
    ...noOperations,
    messages: {},
    locale: ref("en"),
    defaultLocale: "en",
    translate: key => key,
  });
  await module.mountPanel({});
  cleanups.push(() => disposePanel?.());
  await vi.waitFor(() => expect(element.querySelector(".rest")?.textContent).toBe("rest of page"));
  expect(element.textContent).toContain("This is not available here");
});

it("direct-places a pure display package member, forwards its slots and attributes host-carried overlays to its scope", async () => {
  vi.stubGlobal("fetch", platformFetch(files));
  const overlay = createPanelOverlayRoot("package-direct", () => true);
  cleanups.push(() => overlay.dispose());
  const element = document.createElement("div");
  document.body.append(element);
  const requests = {
    request: async (path: string) => {
      if (path === `/component-packages/${encodeURIComponent(name)}`) return Response.json(release);
      throw new Error(`Nothing at ${path}`);
    },
  };
  let disposePanel: (() => void) | undefined;
  const module = panelModuleFor({
    mounted: mount => { disposePanel = mount.dispose; },
    element,
    template: "<package-card><em class=\"slot-text\">slot text</em></package-card>",
    install: (app) => { app.use(createI18n({ legacy: false, locale: "en", messages: { en: publicEn } })); },
    manifest: { state: {}, members: {}, components: { "package-card": `${name}:Example` } },
    panelDomainComponents: {
      [`${name}:Example`]: { componentId: `${name}:Example`, packageRef: name },
    },
    run: directRun({
      pageKey: "package-direct", url: () => "/package-direct", label: () => "Package direct", initial: {},
      overlayRoot: overlay.element, windowOverlayRoot: overlay.windowElement,
    }),
    requests,
    use: null,
    read: async () => ({ status: "ready", value: {} as never }),
    ...noOperations,
    messages: {},
    locale: ref("en"),
    defaultLocale: "en",
    translate: key => key,
  });
  await module.mountPanel({});
  cleanups.push(() => disposePanel?.());

  const drawn = await vi.waitFor(() => {
    const found = element.querySelector<HTMLElement>(".package-example");
    if (!found) throw new Error("The package member is not drawn");
    return found;
  });
  expect(drawn.textContent).toBe("From the packageslot text");
  expect(drawn.querySelector(".slot-text")?.textContent).toBe("slot text");

  const scopeRoot = drawn.closest<HTMLElement>(`[${COMPONENT_PACKAGE_SCOPE_ATTR}]`)!;
  const trigger = element.querySelector<HTMLElement>(".open-package-dialog");
  expect(trigger).toBeTruthy();
  trigger!.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  await vi.waitFor(() => {
    if (!overlay.element.querySelector(".package-dialog-copy")) throw new Error("The package dialog is not carried by the host overlay root");
  });
  await settle();
  expect(overlay.element.querySelector(".el-overlay")?.getAttribute(COMPONENT_PACKAGE_SCOPE_ATTR))
    .toBe(scopeRoot.getAttribute(COMPONENT_PACKAGE_SCOPE_ATTR));
  expect(overlay.element.querySelector("[role='dialog']")?.getAttribute(COMPONENT_PACKAGE_SCOPE_ATTR))
    .toBe(scopeRoot.getAttribute(COMPONENT_PACKAGE_SCOPE_ATTR));

  scopeRoot.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
  const popper = document.createElement("div");
  popper.className = "el-popper";
  overlay.element.append(popper);
  await settle();
  expect(popper.getAttribute(COMPONENT_PACKAGE_SCOPE_ATTR)).toBe(scopeRoot.getAttribute(COMPONENT_PACKAGE_SCOPE_ATTR));
});



it("does not guess overlay ownership from the only active package and clears it after outside interaction", async () => {
  vi.stubGlobal("fetch", platformFetch(files));
  const overlay = createPanelOverlayRoot("package-ownership", () => true);
  cleanups.push(() => overlay.dispose());
  const reader: ComponentPackageReader = { resolve: async () => release };
  const component = await packageComponent(`${name}:Example`, reader);
  const view = mountComponent(component);
  await vi.waitFor(() => {
    if (!view.element.querySelector(".package-example")) throw new Error("The package component is not drawn");
  });
  const scopeRoot = view.element.querySelector<HTMLElement>(`[${COMPONENT_PACKAGE_SCOPE_ATTR}]`)!;
  const token = scopeRoot.getAttribute(COMPONENT_PACKAGE_SCOPE_ATTR);
  expect(token).toBeTruthy();

  const unattributed = document.createElement("div");
  unattributed.className = "el-popper";
  overlay.element.append(unattributed);
  await settle();
  expect(unattributed.getAttribute(COMPONENT_PACKAGE_SCOPE_ATTR)).toBeNull();

  scopeRoot.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
  const triggered = document.createElement("div");
  triggered.className = "el-popper";
  overlay.element.append(triggered);
  await settle();
  expect(triggered.getAttribute(COMPONENT_PACKAGE_SCOPE_ATTR)).toBe(token);

  document.body.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
  const embedded = document.createElement("div");
  embedded.className = "el-popper";
  const embeddedPackage = document.createElement("span");
  embeddedPackage.setAttribute(COMPONENT_PACKAGE_SCOPE_ATTR, token!);
  embeddedPackage.setAttribute(COMPONENT_PACKAGE_ROOT_ATTR, "");
  embedded.append(embeddedPackage);
  overlay.element.append(embedded);
  await settle();
  expect(embedded.getAttribute(COMPONENT_PACKAGE_SCOPE_ATTR)).toBeNull();

  document.body.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
  const outside = document.createElement("div");
  outside.className = "el-popper";
  overlay.element.append(outside);
  await settle();
  expect(outside.getAttribute(COMPONENT_PACKAGE_SCOPE_ATTR)).toBeNull();
});

it("carries its scope into an initially open SDK dialog even when another package is active", async () => {
  const makeRelease = (pkg: string, digit: string): ComponentPackageResponse => ({
    name: pkg, version: "1.0.0", author: "Example", digest: digit.repeat(64), artifactRoot: `/apps-sdk/component-packages/${pkg.replace(/^@/u, "").replaceAll("/", "-")}/`,
    components: [{ componentId: `${pkg}:Holder`, module: pkg, exportName: "Holder", role: "presentation", meaning: "Holder", data: {}, ports: { props: [], events: [], slots: [] } }] as never,
    entries: { [pkg]: "dist/entry.mjs" },
    styles: [],
  });
  const plainName = "@example/plain-pkg";
  const dialogName = "@example/dialog-pkg";
  const plain = makeRelease(plainName, "6");
  const dialog = makeRelease(dialogName, "7");
  vi.stubGlobal("fetch", platformFetch({
    [`${plain.artifactRoot}dist/entry.mjs`]: 'import { h } from "vue"; export const Holder = { setup: () => () => h("p", { class: "plain-holder" }, "Plain") };',
    [`${dialog.artifactRoot}dist/entry.mjs`]: [
      'import { h } from "vue";',
      'import { SdkDialog } from "@ontomato/sdk/ui";',
      'export const Holder = { setup: () => () => [h("p", { class: "dialog-holder" }, "Dialog owner"), h(SdkDialog, { modelValue: true, title: "Programmatic" }, () => h("span", { class: "programmatic-dialog-copy" }, "Programmatic dialog"))] };',
    ].join("\n"),
  }));
  const plainComponent = await packageComponent(`${plainName}:Holder`, { resolve: async () => plain });
  const dialogComponent = await packageComponent(`${dialogName}:Holder`, { resolve: async () => dialog });
  mountComponent(plainComponent);
  mountComponent(dialogComponent);

  await vi.waitFor(() => {
    if (!document.body.querySelector(".programmatic-dialog-copy")) throw new Error("The programmatic dialog is not open");
  });
  await settle();
  const owner = document.body.querySelector<HTMLElement>(".dialog-holder")!;
  const token = owner.closest(`[${COMPONENT_PACKAGE_SCOPE_ATTR}]`)?.getAttribute(COMPONENT_PACKAGE_SCOPE_ATTR);
  expect(token).toBeTruthy();
  expect(document.body.querySelector(".el-dialog")?.getAttribute(COMPONENT_PACKAGE_SCOPE_ATTR)).toBe(token);
  expect(document.body.querySelector(".el-overlay")?.getAttribute(COMPONENT_PACKAGE_SCOPE_ATTR)).toBe(token);
});

it("shows a local unavailable state when reloading a released package fails", async () => {
  const reloadName = "@example/reload-pkg";
  const reloadId = `${reloadName}:Example`;
  const reloadRoot = "/apps-sdk/component-packages/example-reload/1.0.0/";
  const reloadRelease: ComponentPackageResponse = {
    name: reloadName, version: "1.0.0", author: "Example", digest: "f".repeat(64), artifactRoot: reloadRoot,
    components: [{ componentId: reloadId, module: reloadName, exportName: "Example", role: "presentation", meaning: "Reload", data: {}, ports: { props: [], events: [], slots: [] } }] as never,
    entries: { [reloadName]: "dist/entry.mjs" },
    styles: [],
  };
  const entryPath = `${reloadRoot}dist/entry.mjs`;
  const table: Record<string, string> = {
    [entryPath]: 'import { h } from "vue"; export const Example = { setup: () => () => h("p", { class: "reload-package" }, "Reloaded") };',
  };
  vi.stubGlobal("fetch", platformFetch(table));
  const loaded = await packageComponent(reloadId, { resolve: async () => reloadRelease });
  const mountWithI18n = () => {
    const element = document.createElement("div");
    document.body.append(element);
    const app = createApp({ render: () => h(loaded) });
    app.use(createI18n({ legacy: false, locale: "en", messages: { en: publicEn } }));
    cleanups.push(() => app.unmount());
    app.mount(element);
    return { app, element };
  };

  const first = mountWithI18n();
  await vi.waitFor(() => expect(first.element.querySelector(".reload-package")?.textContent).toBe("Reloaded"));
  first.app.unmount();
  await settle();
  delete table[entryPath];

  const second = mountWithI18n();
  await vi.waitFor(() => {
    if (!second.element.textContent?.includes("This is not available here")) throw new Error("The failed reload did not show its local unavailable state");
  });
});

it("checks the selected release again for a new panel use while same-release artifacts stay reused", async () => {
  const versionedName = "@example/versioned-pkg";
  const versionedId = `${versionedName}:Example`;
  const versionedRelease = (digit: "1" | "2"): ComponentPackageResponse => ({
    name: versionedName, version: `1.0.${digit}`, author: "Example", digest: digit.repeat(64),
    artifactRoot: `/apps-sdk/component-packages/example-versioned/1.0.${digit}/`,
    components: [{ componentId: versionedId, module: versionedName, exportName: "Example", role: "presentation", meaning: "Versioned", data: {}, ports: { props: [], events: [], slots: [] } }] as never,
    entries: { [versionedName]: "dist/entry.mjs" },
    styles: [],
  });
  const one = versionedRelease("1");
  const two = versionedRelease("2");
  let current = one;
  const fetchMock = platformFetch({
    [`${one.artifactRoot}dist/entry.mjs`]: 'import { h } from "vue"; export const Example = { setup: () => () => h("p", { class: "version-one" }, "Version one") };',
    [`${two.artifactRoot}dist/entry.mjs`]: 'import { h } from "vue"; export const Example = { setup: () => () => h("p", { class: "version-two" }, "Version two") };',
  });
  vi.stubGlobal("fetch", fetchMock);
  const resolve = vi.fn(async () => current);
  const reader: ComponentPackageReader = { resolve };

  const first = await packageComponent(versionedId, reader);
  expect(await packageComponent(versionedId, reader)).toBe(first);
  expect(resolve).toHaveBeenCalledTimes(1);

  current = two;
  revalidateComponentPackageReleases();
  const upgraded = await packageComponent(versionedId, reader);
  expect(resolve).toHaveBeenCalledTimes(2);
  expect(upgraded).not.toBe(first);

  const firstView = mountComponent(first);
  const upgradedView = mountComponent(upgraded);
  await vi.waitFor(() => expect(firstView.element.querySelector(".version-one")?.textContent).toBe("Version one"));
  await vi.waitFor(() => expect(upgradedView.element.querySelector(".version-two")?.textContent).toBe("Version two"));

  const twoEntryReads = () => fetchMock.mock.calls.filter(([input]) => String(input).endsWith("1.0.2/dist/entry.mjs")).length;
  const readsBeforeRepeat = twoEntryReads();
  revalidateComponentPackageReleases();
  expect(await packageComponent(versionedId, reader)).toBe(upgraded);
  expect(resolve).toHaveBeenCalledTimes(3);
  expect(twoEntryReads()).toBe(readsBeforeRepeat);
});

it("does not let an older resolution finishing late replace the newer release", async () => {
  const racingName = "@example/racing-pkg";
  const racingId = `${racingName}:Example`;
  const racingRelease = (digit: "1" | "2"): ComponentPackageResponse => ({
    name: racingName, version: `1.0.${digit}`, author: "Example", digest: digit.repeat(64),
    artifactRoot: `/apps-sdk/component-packages/example-racing/1.0.${digit}/`,
    components: [{ componentId: racingId, module: racingName, exportName: "Example", role: "presentation", meaning: "Racing", data: {}, ports: { props: [], events: [], slots: [] } }] as never,
    entries: { [racingName]: "dist/entry.mjs" },
    styles: [],
  });
  const one = racingRelease("1");
  const two = racingRelease("2");
  vi.stubGlobal("fetch", platformFetch({
    [`${one.artifactRoot}dist/entry.mjs`]: 'import { h } from "vue"; export const Example = { setup: () => () => h("p", "One") };',
    [`${two.artifactRoot}dist/entry.mjs`]: 'import { h } from "vue"; export const Example = { setup: () => () => h("p", "Two") };',
  }));
  const resolutions: ((release: ComponentPackageResponse) => void)[] = [];
  const resolve = vi.fn(() => new Promise<ComponentPackageResponse>(resolveResolution => {
    resolutions.push(resolveResolution);
  }));
  const reader: ComponentPackageReader = { resolve };

  const firstRequest = packageComponent(racingId, reader);
  await vi.waitFor(() => expect(resolve).toHaveBeenCalledTimes(1));
  revalidateComponentPackageReleases();
  const upgradedRequest = packageComponent(racingId, reader);
  await vi.waitFor(() => expect(resolve).toHaveBeenCalledTimes(2));

  resolutions[1]!(two);
  const upgraded = await upgradedRequest;
  resolutions[0]!(one);
  const first = await firstRequest;
  expect(first).not.toBe(upgraded);
  expect(await packageComponent(racingId, reader)).toBe(upgraded);
  expect(resolve).toHaveBeenCalledTimes(2);
});

it("re-resolves the same package when the credential changes and reuses it within one authorization scope", async () => {
  clearAuth();
  const authName = "@example/auth-pkg";
  const authRoot = "/apps-sdk/component-packages/example-auth/1.0.0-jkl/";
  const authRelease: ComponentPackageResponse = {
    name: authName, version: "1.0.0", author: "Example", digest: "e".repeat(64), artifactRoot: authRoot,
    components: [{ componentId: `${authName}:Example`, module: authName, exportName: "Example", role: "presentation", meaning: "Auth", data: {}, ports: { props: [], events: [], slots: [] } }] as never,
    entries: { [authName]: "dist/entry.mjs" },
    styles: [],
  };
  vi.stubGlobal("fetch", platformFetch({
    [`${authRoot}dist/entry.mjs`]: 'import { h } from "vue"; export const Example = { setup: () => () => h("p", { class: "auth-package" }, "Auth package") };',
  }));
  const resolve = vi.fn(async () => authRelease);
  const reader: ComponentPackageReader = { resolve };
  const id = `${authName}:Example`;

  const initial = await packageComponent(id, reader);
  expect(await packageComponent(id, reader)).toBe(initial);
  expect(resolve).toHaveBeenCalledTimes(1);
  const visible = mountComponent(initial);
  await vi.waitFor(() => expect(visible.element.querySelector(".auth-package")?.textContent).toBe("Auth package"));

  setToken("token-a");
  const forTokenA = await packageComponent(id, reader);
  expect(resolve).toHaveBeenCalledTimes(2);
  expect(visible.element.textContent).toBe("");

  expect(await packageComponent(id, reader)).toBe(forTokenA);
  expect(resolve).toHaveBeenCalledTimes(2);

  setToken("token-b");
  await packageComponent(id, reader);
  expect(resolve).toHaveBeenCalledTimes(3);
});
