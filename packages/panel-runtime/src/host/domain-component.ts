import * as Vue from "vue";
import { memberSdk } from "../direct";
import { getPanelSdkCatalog } from "../sdk-catalog";
import type { DomainComponentRuntime } from "@ontomato/contracts/domain-components";
import type { ComponentOfficialSpecifier } from "@ontomato/contracts/panel-module";
import { evaluateComponentModule, useTemplateCompiler } from "./panel-module";

const components = new Map<string, { source: DomainComponentRuntime["source"]; component: Promise<Vue.Component> }>();

function officialLoaders(): Readonly<Record<ComponentOfficialSpecifier, () => Promise<Readonly<Record<string, unknown>>> | Readonly<Record<string, unknown>>>> {
  return {
    vue: () => Vue as unknown as Record<string, unknown>,
    "@ontomato/sdk/panel": () => memberSdk,
    ...getPanelSdkCatalog().officialModuleLoaders,
  };
}

async function load({ componentId, source }: DomainComponentRuntime): Promise<Vue.Component> {
  await useTemplateCompiler();
  if (source.module === undefined) return { template: source.template };
  const { default: component } = await evaluateComponentModule(source.module, officialLoaders());
  if (!component || typeof component !== "object")
    throw new Error(`Component '${componentId}' must export Vue component options`);
  return { ...component, template: source.template };
}

export function loadDomainComponent(runtime: DomainComponentRuntime) {
  const key = JSON.stringify([runtime.domainId, runtime.componentId, runtime.revision]);
  const cached = components.get(key);
  if (cached?.source.template === runtime.source.template && cached.source.module === runtime.source.module) return cached.component;
  const component = load(runtime);
  components.set(key, { source: runtime.source, component });
  return component;
}
