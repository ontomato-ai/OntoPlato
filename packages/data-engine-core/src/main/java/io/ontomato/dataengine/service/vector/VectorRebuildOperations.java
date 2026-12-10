package io.ontomato.dataengine.service.vector;

import static com.alibaba.fastjson2.JSONObject.of;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.Declaration;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.LabelSource;
import io.ontomato.dataengine.service.ModelSettingsPanelCopy;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.ResourceBundle;
import java.util.TreeMap;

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
        var messages = new LabelSource(BUNDLE, COPY + "vector.");
        var fallbacks = new LabelSource(locale -> new TreeMap<>(Map.of(
                FAILED, "Unable to start vector rebuild",
                PAUSE_FAILED, "Unable to pause vector rebuild",
                STATUS_FAILED, "Owner request failed: /businessConfig/vectorRebuildStatus")));
        var rebuild = operation("rebuildVectors", permission, "VECTOR_REBUILD_FAILED", FAILED, COPY + "vector.started")
                .fluentPut("impact", of("fromOwner", true, "nullable", true, "path", IMPACT_PATH, "authErrors", "preserve",
                        "failureCode", "MODEL_SETTINGS_UNAVAILABLE", "failureKey", STATUS_FAILED));
        var pause = operation("pauseVectorRebuild", permission, "VECTOR_REBUILD_PAUSE_FAILED", PAUSE_FAILED, COPY + "vector.paused");
        return List.of(
                new Declaration(rebuild, actions, new LabelSource(BUNDLE, IMPACT), messages, fallbacks, ModelSettingsPanelCopy.USAGE_TITLE_SOURCE),
                new Declaration(pause, actions, messages, fallbacks, ModelSettingsPanelCopy.USAGE_TITLE_SOURCE));
    }

    private static JSONObject operation(String name, String permission, String failureCode, String failureKey, String messageKey) {
        var empty = of("type", "object", "properties", of(), "additionalProperties", false,
                "$schema", "http://json-schema.org/draft-07/schema#");
        return of("id", "modelUsage." + name, "objectType", TYPE, "labelKey", COPY + "operations." + name,
                "kind", "action", "effect", "write", "batch", false,
                "target", of("source", "input", "input", "usage"), "targetKey", of("const", DOMAIN),
                "targetLabelKey", ModelSettingsPanelCopy.USAGE_TITLE, "permission", permission,
                "inputSchema", empty, "resultSchema", empty,
                "request", of("path", "/businessConfig/" + name, "body", "input", "authErrors", "preserve",
                        "failureCode", failureCode, "failureKey", failureKey),
                "result", of("value", of(), "objectTypes", List.of(TYPE), "objects", List.of(of("from", "target")),
                        "message", of("key", messageKey)));
    }

    public static JSONObject impact(VectorRebuildStatus status, Locale locale) {
        if (!status.isCanRebuild()) return null;
        var target = of("objectType", TYPE, "primaryKey", DOMAIN);
        var summary = ResourceBundle.getBundle(BUNDLE, locale,
                ResourceBundle.Control.getNoFallbackControl(ResourceBundle.Control.FORMAT_PROPERTIES)).getString(IMPACT);
        return of("summary", summary, "objects", List.of(of("target", target, "label", ModelSettingsPanelCopy.usageTitle(locale))),
                "total", 1);
    }
}
