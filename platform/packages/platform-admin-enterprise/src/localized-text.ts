/**
 * Picks display text supplied by an identity plugin without trusting a preferred order declared by the plugin:
 * exact interface locale, its language prefix, the product's two fallback languages, then the first non-empty value.
 */
export function localizedText(
  values: Record<string, string> | null | undefined,
  locale: string,
  fallback: string
): string {
  if (!values) return fallback;
  const candidates = new Set<string>();
  if (locale) {
    candidates.add(locale);
    const language = locale.split("-", 1)[0];
    if (language && language !== locale) candidates.add(language);
  }
  candidates.add("zh-CN");
  candidates.add("en");
  for (const key of candidates) {
    const value = values[key];
    if (typeof value === "string" && value.trim()) return value;
  }
  for (const value of Object.values(values)) {
    if (typeof value === "string" && value.trim()) return value;
  }
  return fallback;
}
