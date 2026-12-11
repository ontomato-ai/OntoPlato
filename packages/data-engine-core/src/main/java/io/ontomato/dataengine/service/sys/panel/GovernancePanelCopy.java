package io.ontomato.dataengine.service.sys.panel;

import io.ontomato.dataengine.paneloperations.PanelOperationBundles;
import java.util.Locale;
import java.util.Map;
import java.util.ResourceBundle;

/** Localized copy for governance panel owners across the 8 supported product locales. */
public final class GovernancePanelCopy {
    private final Locale locale;
    private final ResourceBundle bundle;

    private GovernancePanelCopy(Locale locale, ResourceBundle bundle) {
        this.locale = locale;
        this.bundle = bundle;
    }

    public static GovernancePanelCopy of(String lang) {
        Locale matched = PanelOperationBundles.normalizeLocale(lang);
        ResourceBundle bundle = PanelOperationBundles.bundle("governance_panel", matched);
        return new GovernancePanelCopy(matched, bundle);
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
