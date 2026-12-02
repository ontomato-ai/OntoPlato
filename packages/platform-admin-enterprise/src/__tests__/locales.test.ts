import { describe, expect, it } from "vitest";
import publicEn from "@ontomato/platform-admin/locales/en";
import { enterpriseLocales } from "../messages";

/** Every leaf of a message tree with its dotted key. */
function leaves(tree: object, prefix = ""): Map<string, string> {
  const out = new Map<string, string>();
  const walk = (node: object, path: string) => {
    for (const [key, value] of Object.entries(node)) {
      const dotted = path ? `${path}.${key}` : key;
      if (value && typeof value === "object") walk(value as object, dotted);
      else out.set(dotted, String(value));
    }
  };
  walk(tree, prefix);
  return out;
}

const english = leaves(publicEn);

/**
 * The enterprise platform's messages are the public English pack plus this edition's translations of its keys
 * (`messages.ts` merges `locales/base/<locale>` over the public pack, and `locales/<locale>` adds the enterprise pages'
 * own keys). A public key whose translation is missing shows the English text in a translated interface, so every
 * locale must hold every public key with its own words.
 */
describe("enterprise platform locales", () => {
  const locales = Object.entries(enterpriseLocales).filter(([locale]) => locale !== "en");

  it("hold every public English key in every locale", () => {
    for (const [locale, { messages }] of locales) {
      const translated = leaves(messages);
      const missing = [...english.keys()].filter((key) => !translated.has(key));
      expect(missing, `${locale}: missing public keys`).toEqual([]);
    }
  });

  it("holds every identity plugin load label in every locale", () => {
    const keys = [
      "superAdmin.identityPlugins.statusReady",
      "superAdmin.identityPlugins.statusDisabled",
      "superAdmin.identityPlugins.statusUnconfigured",
      "superAdmin.identityPlugins.statusIncompatible",
      "superAdmin.identityPlugins.statusFailed",
      "superAdmin.identityPlugins.statusMissing",
      "superAdmin.identityPlugins.pluginDir",
      "superAdmin.identityPlugins.jarName",
      "superAdmin.identityPlugins.declaredApiVersion",
      "superAdmin.identityPlugins.expectedApiVersion",
    ];
    for (const [locale, { messages }] of Object.entries(enterpriseLocales)) {
      const translated = leaves(messages);
      expect(keys.filter((key) => !translated.has(key)), `${locale}: missing identity plugin statuses`).toEqual([]);
    }
  });

  it("carry each public key in the locale's own words, not in English", () => {
    // Values that read the same in every language: product and protocol names, punctuation, and each language's own
    // name in the language switcher (`lang.<code>`, written so a reader finds their language whatever the interface).
    const languageNeutral = /^[A-Za-z0-9 ._/:+()-]*$/;
    for (const [locale, { messages }] of locales) {
      const translated = leaves(messages);
      const leftInEnglish = [...english.entries()]
        .filter(([key]) => !key.startsWith("lang."))
        // A pattern of placeholders and punctuation only (`{provider} / {model}: {detail}`) has no words to translate.
        .filter(([, text]) => !languageNeutral.test(text.replace(/\{\w+\}/g, "")))
        .filter(([key, text]) => translated.get(key) === text)
        .map(([key]) => key);
      expect(leftInEnglish, `${locale}: left in English`).toEqual([]);
    }
  });
});
