package io.ontomato.dataengine.service.sys.panel;

import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.ResourceBundle;

/** Localized copy for enterprise governance panel owners across the 8 supported product locales. */
public final class GovernancePanelCopy {
    private static final List<Locale> LOCALES = List.of("en", "zh-CN", "zh-TW", "ja", "fr", "de", "it", "ar")
            .stream().map(Locale::forLanguageTag).toList();

    private final Locale locale;
    private final ResourceBundle bundle;

    private GovernancePanelCopy(Locale locale, ResourceBundle bundle) {
        this.locale = locale;
        this.bundle = bundle;
    }

    public static GovernancePanelCopy of(String lang) {
        Locale requested = (lang == null || lang.isBlank()) ? Locale.ENGLISH : Locale.forLanguageTag(lang.replace('_', '-'));
        Locale matched = matchLocale(requested);
        ResourceBundle bundle = ResourceBundle.getBundle(
                "governance_panel",
                matched,
                ResourceBundle.Control.getNoFallbackControl(ResourceBundle.Control.FORMAT_PROPERTIES));
        return new GovernancePanelCopy(matched, bundle);
    }

    private static Locale matchLocale(Locale requested) {
        for (Locale supported : LOCALES) {
            if (supported.equals(requested)) return supported;
        }
        String language = requested.getLanguage();
        if ("zh".equalsIgnoreCase(language)) {
            String region = requested.getCountry();
            if ("TW".equalsIgnoreCase(region) || "HK".equalsIgnoreCase(region) || "MO".equalsIgnoreCase(region)) {
                return Locale.forLanguageTag("zh-TW");
            }
            return Locale.forLanguageTag("zh-CN");
        }
        for (Locale supported : LOCALES) {
            if (supported.getLanguage().equalsIgnoreCase(language)) return supported;
        }
        return Locale.ENGLISH;
    }

    public Locale locale() {
        return locale;
    }

    public String tag() {
        return locale.toLanguageTag();
    }

    public String get(String key) {
        return bundle.getString(key);
    }

    public String getOrDefault(String key, String fallback) {
        return bundle.containsKey(key) ? bundle.getString(key) : fallback;
    }

    public String format(String key, Map<String, ?> params) {
        String text = get(key);
        if (params == null || params.isEmpty()) return text;
        for (Map.Entry<String, ?> entry : params.entrySet()) {
            text = text.replace("{" + entry.getKey() + "}", String.valueOf(entry.getValue()));
        }
        return text;
    }
}
