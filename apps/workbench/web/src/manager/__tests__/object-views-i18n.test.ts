import { expect, it } from "vitest";
import { englishMessages } from "@ontomato/ontology-manager/i18n";
import { enterpriseMessages } from "../language";
import { objectViewMessages } from "../locales/object-views";

it("assembles every object view translation with matching interpolation parameters", () => {
  const keys = Object.keys(englishMessages.ontology).filter(key => key.startsWith("ov")) as Array<keyof typeof objectViewMessages["zh-CN"]>;
  const parameters = (text: string) => [...text.matchAll(/\{\w+\}/g)].map(match => match[0]).sort();
  for (const [locale, messages] of Object.entries(objectViewMessages)) {
    expect(keys.filter(key => !Object.hasOwn(messages, key))).toEqual([]);
    for (const key of keys) {
      expect(messages[key].trim()).not.toBe("");
      expect(parameters(messages[key])).toEqual(parameters(englishMessages.ontology[key]));
      expect(enterpriseMessages[locale].ontology[key]).toBe(messages[key]);
    }
  }
});
