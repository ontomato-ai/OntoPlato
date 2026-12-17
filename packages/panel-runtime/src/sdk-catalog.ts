import type { Component } from "vue";
import type { ComponentPackageReader } from "./core/component-packages";
import type { ComponentMetadata } from "./core/components";
import type { ComponentOfficialSpecifier } from "@ontomato/contracts/panel-module";

export type OfficialSdkModuleSpecifier = Exclude<ComponentOfficialSpecifier, "vue" | "@ontomato/sdk/panel">;

export type OfficialSdkModuleLoaders = Readonly<
  Record<OfficialSdkModuleSpecifier, () => Promise<Readonly<Record<string, unknown>>>>
>;

/**
 * Port supplied by `@ontomato/apps-sdk` (Layer 2B) so `@ontomato/panel-runtime` (Layer 2A)
 * can resolve official SDK catalogue components and official module entries without importing
 * `@ontomato/apps-sdk` at compile time.
 */
export interface PanelSdkCatalogPort {
  componentFor(id: string, readPackage?: ComponentPackageReader): Promise<Component>;
  componentMeta(id: string): ComponentMetadata;
  findComponentMeta(id: string): ComponentMetadata | undefined;
  preloadCatalogueComponents(ids: readonly string[]): Promise<void>;
  baseComponents: Readonly<Record<string, () => Promise<Component>>>;
  elementComponents: Readonly<Record<string, () => Promise<Component>>>;
  secretDeliveryDialog: Component;
  officialModuleLoaders: OfficialSdkModuleLoaders;
}

let registeredCatalog: PanelSdkCatalogPort | null = null;

export function registerPanelSdkCatalog(catalog: PanelSdkCatalogPort): void {
  registeredCatalog = catalog;
}

export function getPanelSdkCatalog(): PanelSdkCatalogPort {
  if (!registeredCatalog) {
    throw new Error("Panel SDK catalog is not registered (import @ontomato/apps-sdk or call registerPanelSdkCatalog first)");
  }
  return registeredCatalog;
}

export function hasPanelSdkCatalog(): boolean {
  return registeredCatalog !== null;
}
