// Bundle the release's template names without loading browser components in the Node checker.
import { isCoreComponent, parserOptions } from "@vue/compiler-dom";
import { camelize, capitalize } from "vue";
import { parse } from "acorn";
import { simple } from "acorn-walk";
import { checkAuthoringTemplate as checkTemplate } from "@ontomato/contracts/panel-check";

export * from "@ontomato/contracts/panel-check";

const registered = new Set(import.meta.env.PANEL_TEMPLATE_COMPONENTS);

// Read static Vue components options without running an author's module.
function localComponents(source, components) {
  const names = new Set(Object.keys(components ?? {}));
  if (!source?.includes("components")) return names;
  const tree = parse(source, { ecmaVersion: "latest", sourceType: "module" });
  const bindings = new Map();
  const resolve = node => node?.type === "Identifier" ? bindings.get(node.name) : node;
  const key = prop => prop.type === "Property" && !prop.computed ? prop.key.name ?? prop.key.value : undefined;
  function collect(options) {
    const root = resolve(options);
    if (root?.type === "CallExpression" && root.callee.name === "defineComponent") return collect(root.arguments[0]);
    if (root?.type !== "ObjectExpression") return;
    const entry = root.properties.find(prop => key(prop) === "components");
    const table = resolve(entry?.value);
    if (table?.type !== "ObjectExpression") return;
    for (const prop of table.properties) {
      const name = key(prop);
      if (name) names.add(name);
    }
  }
  simple(tree, {
    VariableDeclarator({ id, init }) {
      if (id.type === "Identifier") bindings.set(id.name, init);
    },
    CallExpression({ callee, arguments: args }) {
      if (callee.name === "mountPanel") collect(args[0]);
    },
    ExportDefaultDeclaration({ declaration }) { collect(declaration); },
  });
  return names;
}

export function checkAuthoringTemplate(template, file, options = {}) {
  const local = localComponents(options.module, options.components);
  return checkTemplate(template, file, {
    ...options,
    isRegisteredTag(name) {
      if (parserOptions.isNativeTag(name) || isCoreComponent(name) || parserOptions.isBuiltInComponent(name)) return true;
      const camel = camelize(name);
      const pascal = capitalize(camel);
      return pascal === "Component" || pascal === "Slot" || pascal === "Template" ||
        registered.has(pascal) || local.has(name) || local.has(camel) || local.has(pascal);
    },
  });
}
