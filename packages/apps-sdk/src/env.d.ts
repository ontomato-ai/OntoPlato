declare module "*.vue" {
  import type { DefineComponent } from "vue";
  const component: DefineComponent<object, object, unknown>;
  export default component;
}

declare module "apps-sdk:element-components" {
  const loaders: Record<string, () => Promise<import("vue").Component>>;
  export default loaders;
}
