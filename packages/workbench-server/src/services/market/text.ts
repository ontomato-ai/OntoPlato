import { tForLocale } from "../../i18n";

export function marketText(locale: string | undefined, key: string, params?: Record<string, string>): string {
  return tForLocale(locale, `panels.market.${key}`, params);
}
