package io.ontomato.dataengine.paneloperations;

import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.PropertyResourceBundle;
import java.util.ResourceBundle;
import java.util.Set;

/** Shared locale normalizer and UTF-8 {@link ResourceBundle} loader for Java panel owners. */
public final class PanelOperationBundles {
    public static final List<String> SUPPORTED_TAGS = List.of("en", "zh-CN", "zh-TW", "ja", "fr", "de", "it", "ar");
    public static final List<Locale> SUPPORTED_LOCALES = SUPPORTED_TAGS.stream().map(Locale::forLanguageTag).toList();
    private static final Set<String> TRADITIONAL_ZH_REGIONS = Set.of("TW", "HK", "MO");
    private static final ResourceBundle.Control NO_FALLBACK =
            ResourceBundle.Control.getNoFallbackControl(ResourceBundle.Control.FORMAT_PROPERTIES);

    private PanelOperationBundles() {}

    public static Locale normalizeLocale(Locale requested) {
        if (requested == null) {
            return Locale.ENGLISH;
        }
        Locale matched = matchSupportedLocale(requested);
        return matched != null ? matched : Locale.ENGLISH;
    }

    public static Locale normalizeLocale(String language) {
        if (language == null || language.isBlank()) {
            return Locale.ENGLISH;
        }
        String trimmed = language.trim().replace('_', '-');
        if (trimmed.indexOf(',') >= 0 || trimmed.indexOf(';') >= 0) {
            try {
                for (Locale.LanguageRange range : Locale.LanguageRange.parse(trimmed)) {
                    if (range.getWeight() <= 0.0) {
                        continue;
                    }
                    String tag = range.getRange();
                    if ("*".equals(tag)) {
                        return Locale.ENGLISH;
                    }
                    Locale matched = matchSupportedLocale(Locale.forLanguageTag(tag));
                    if (matched != null) {
                        return matched;
                    }
                }
                return Locale.ENGLISH;
            } catch (IllegalArgumentException ignored) {
                // Fall back to single-tag matching below.
            }
        }
        Locale matched = matchSupportedLocale(Locale.forLanguageTag(trimmed));
        return matched != null ? matched : Locale.ENGLISH;
    }

    public static ResourceBundle bundle(String baseName, Locale locale) {
        return ResourceBundle.getBundle(baseName, normalizeLocale(locale), NO_FALLBACK);
    }

    public static ResourceBundle bundle(String baseName, String language) {
        return bundle(baseName, normalizeLocale(language));
    }

    public static String text(String baseName, Locale locale, String key) {
        return bundle(baseName, locale).getString(key);
    }

    public static String text(String baseName, String language, String key) {
        return bundle(baseName, language).getString(key);
    }

    public static String format(String baseName, Locale locale, String key, Map<String, ?> params) {
        return interpolate(text(baseName, locale, key), params);
    }

    public static String format(String baseName, String language, String key, Map<String, ?> params) {
        return interpolate(text(baseName, language, key), params);
    }

    public static String format(String baseName, Locale locale, String key, Object... pairs) {
        if (pairs.length % 2 != 0) {
            throw new IllegalArgumentException("Expected key/value parameter pairs");
        }
        String value = text(baseName, locale, key);
        for (int i = 0; i < pairs.length; i += 2) {
            value = value.replace("{" + pairs[i] + "}", String.valueOf(pairs[i + 1]));
        }
        return value;
    }

    /** Loads an exact locale file without a parent bundle so missing keys fail catalog export loudly. */
    static ResourceBundle exactLocaleBundle(String baseName, String localeTag) throws IOException {
        String suffix = "en".equals(localeTag) ? "" : "_" + localeTag.replace('-', '_');
        String path = "/" + baseName + suffix + ".properties";
        var stream = PanelOperationBundles.class.getResourceAsStream(path);
        if (stream == null) {
            throw new IOException("Missing locale bundle resource: " + path);
        }
        try (var reader = new InputStreamReader(stream, StandardCharsets.UTF_8)) {
            return new PropertyResourceBundle(reader);
        }
    }

    private static Locale matchSupportedLocale(Locale requested) {
        for (Locale supported : SUPPORTED_LOCALES) {
            if (supported.equals(requested)) {
                return supported;
            }
        }
        String language = requested.getLanguage();
        if ("zh".equalsIgnoreCase(language)) {
            String region = requested.getCountry().toUpperCase(Locale.ROOT);
            if ("Hant".equalsIgnoreCase(requested.getScript()) || TRADITIONAL_ZH_REGIONS.contains(region)) {
                return Locale.TAIWAN;
            }
            return Locale.SIMPLIFIED_CHINESE;
        }
        for (Locale supported : SUPPORTED_LOCALES) {
            if (supported.getLanguage().equalsIgnoreCase(language)) {
                return supported;
            }
        }
        return null;
    }

    private static String interpolate(String text, Map<String, ?> params) {
        if (params == null || params.isEmpty()) {
            return text;
        }
        String result = text;
        for (Map.Entry<String, ?> entry : params.entrySet()) {
            result = result.replace("{" + entry.getKey() + "}", String.valueOf(entry.getValue()));
        }
        return result;
    }
}
