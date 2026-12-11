package io.ontomato.dataengine.service.vector;

import static com.alibaba.fastjson2.JSONObject.of;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.Declaration;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.LabelSource;
import io.ontomato.dataengine.service.ModelSettingsPanelCopy;
import java.util.List;
import java.util.Locale;
import java.util.ResourceBundle;

public final class VectorRebuildOperations {
    private static final String TYPE = "platform:ModelUsage";
    private static final String DOMAIN = "domain";
    private static final String COPY = "panels.modelSettings.";
    private static final String BUNDLE = "vector_rebuild_operations";
    private static final String IMPACT = COPY + "impact.rebuildVectors";
    private static final String FAILED = "Vector.rebuild.failed";
    private static final String PAUSE_FAILED = "Vector.rebuild.pauseFailed";
    private static final String STATUS_FAILED = "Vector.rebuild.statusFailed";
    public static final String IMPACT_PATH = "/internal/panel/vector-rebuild/impact";

    private VectorRebuildOperations() {}

    public static List<Declaration> declarations(String permission) {
        var actions = new LabelSource(BUNDLE, COPY + "operations.");
        var fallbacks = new LabelSource(BUNDLE, "Vector.rebuild.");
        var rebuild = operation("rebuildVectors", permission)
                .fluentPut("impact", of("fromOwner", true, "nullable", true, "path", IMPACT_PATH, "authErrors", "preserve",
                        "failureCode", "MODEL_SETTINGS_UNAVAILABLE", "failureKey", STATUS_FAILED));
        var pause = operation("pauseVectorRebuild", permission);
        return List.of(
                new Declaration(rebuild, actions, new LabelSource(BUNDLE, IMPACT), fallbacks, ModelSettingsPanelCopy.USAGE_TITLE_SOURCE),
                new Declaration(pause, actions, fallbacks, ModelSettingsPanelCopy.USAGE_TITLE_SOURCE));
    }

    private static JSONObject operation(String name, String permission) {
        var empty = of("type", "object", "properties", of(), "additionalProperties", false,
                "$schema", "http://json-schema.org/draft-07/schema#");
        return of("id", "modelUsage." + name, "objectType", TYPE, "labelKey", COPY + "operations." + name,
                "kind", "action", "effect", "write", "batch", false,
                "target", of("source", "input", "input", "usage"), "targetKey", of("const", DOMAIN),
                "targetLabelKey", ModelSettingsPanelCopy.USAGE_TITLE, "requiredManagement", permission,
                "inputSchema", empty, "resultSchema", empty,
                "request", of("path", "/businessConfig/" + name, "body", "input", "response", "ownerReceipt", "authErrors", "preserve"),
                "result", of("value", of(), "objectTypes", List.of(TYPE), "objects", List.of(of("from", "target"))));
    }

    public static String startedMessage(Locale locale) {
        return text(locale, COPY + "vector.started");
    }

    public static String pausedMessage(Locale locale) {
        return text(locale, COPY + "vector.paused");
    }

    public static String failedMessage(Locale locale) {
        return text(locale, FAILED);
    }

    public static String pauseFailedMessage(Locale locale) {
        return text(locale, PAUSE_FAILED);
    }

    public static JSONObject impact(VectorRebuildStatus status, Locale locale) {
        if (!status.isCanRebuild()) return null;
        var target = of("objectType", TYPE, "primaryKey", DOMAIN);
        var summary = text(locale, IMPACT);
        return of("summary", summary, "objects", List.of(of("target", target, "label", ModelSettingsPanelCopy.usageTitle(locale))),
                "total", 1);
    }

    private static String text(Locale locale, String key) {
        Locale resolved = locale == null ? Locale.ENGLISH : locale;
        if ("zh".equals(resolved.getLanguage())) {
            resolved = "Hant".equals(resolved.getScript()) || List.of("TW", "HK", "MO").contains(resolved.getCountry())
                    ? Locale.TAIWAN : Locale.SIMPLIFIED_CHINESE;
        }
        return ResourceBundle.getBundle(BUNDLE, resolved,
                ResourceBundle.Control.getNoFallbackControl(ResourceBundle.Control.FORMAT_PROPERTIES)).getString(key);
    }
}
