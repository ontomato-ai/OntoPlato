package io.ontomato.dataengine.controller;

import static com.alibaba.fastjson2.JSONObject.of;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.Declaration;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.LabelSource;
import io.ontomato.dataengine.paneloperations.PanelOperationSchemas;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.References;
import java.util.List;
import java.util.Locale;
import java.util.ResourceBundle;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

/** Panel commands and result shapes owned by the metric definition. */
public final class MetricViewPanelOperations {
    static final String SAVE_PATH = "/metricView/panel/save";
    static final String DELETE_IMPACT_PATH = "/metricView/panel/delete/inspect";
    static final String TEST_PATH = "/metricView/panel/test";
    static final String TEST_EXECUTE_PATH = "/metricView/panel/testExecute";
    static final String COPY = "panels.metricView.";
    private static final String BUNDLE = "metric_view_panel";
    private static final String TYPE = "platform:MetricView";
    private static final String FUNCTION = "platform:Function";
    private static final String IMPACT_KEY = "panels.confirmation.deleteMetricViewImpact";
    private static final String SCHEMA = "http://json-schema.org/draft-07/schema#";

    private MetricViewPanelOperations() {}

    public static List<Declaration> declarations() {
        var labels = new LabelSource(BUNDLE, COPY);
        var related = List.of(TYPE, FUNCTION);
        var target = of("from", "target");
        var savedId = of("from", "data.id", "objectType", TYPE);
        var saved = schema(of("id", key()), List.of("id"), true);
        var empty = schema(of(), List.of(), false);
        var selected = of("source", "input", "input", "metric");
        var draft = of("source", "draft");
        var record = request("/metricView/queryById", "METRIC_VIEW_UNAVAILABLE", "targetReadFailed")
                .fluentPut("labelField", "name").fluentPut("allowEmptyLabel", true);

        var saveInput = PanelOperationSchemas.formSaveInput();
        saveInput.getJSONObject("properties").putAll(of("publicationAccess", publicationAccess(), "explanationRef", key()));
        var save = operation(TYPE + ".save", "save", "form.save", "write", false, draft, saveInput, saved)
                .fluentPut("create", true)
                .fluentPut("requiredManagement", io.ontomato.dataengine.service.authorization.ObjectSave.METRIC)
                .fluentPut("trimInput", List.of("/publicationAccess/policyId"))
                .fluentPut("request", of("path", SAVE_PATH, "body", "call", "response", "ownerReceipt"))
                .fluentPut("result", of("objects", List.of(savedId), "objectTypes", related));
        var delete = operation("metricViews.delete", "delete", "action", "write", false, selected, empty, empty)
                .fluentPut("record", record)
                .fluentPut("availability", of("read", "deleteRefusal"))
                .fluentPut("impact", request(DELETE_IMPACT_PATH, "METRIC_VIEW_UNAVAILABLE", "targetReadFailed")
                        .fluentPut("fromOwner", true).fluentPut("httpErrors", "ownerRecord"))
                .fluentPut("request", request("/metricView/delete", "METRIC_VIEW_DELETE_FAILED", "deleteFailed")
                        .fluentPut("targetField", "id"))
                .fluentPut("result", of("fields", List.of(), "objects", List.of(target),
                        "objectTypes", related, "removed", List.of(target)));
        var statusInput = schema(of("status", of("type", "string",
                        "enum", List.of(MetricView.STATUS_PENDING_REVIEW, MetricView.STATUS_PUBLISHED, MetricView.STATUS_UNUSED)),
                "publicationAccess", publicationAccess()), List.of("status"), false);
        var status = operation("metricViews.setStatus", "setStatus", "action", "write", true, selected, statusInput, saved)
                .fluentPut("record", record)
                .fluentPut("trimInput", List.of("/publicationAccess/policyId"))
                .fluentPut("request", request("/metricView/setStatus", "METRIC_VIEW_STATUS_FAILED", "statusFailed")
                        .fluentPut("batch", of("groupBy", of("source", "input"), "idsField", "ids")))
                .fluentPut("result", of("objects", List.of(savedId), "objectTypes", List.of(TYPE)));
        var markdown = schema(of("kind", of("const", "markdown"), "markdown", of("type", "string")),
                List.of("kind", "markdown"), false);
        var truncation = schema(of("rowLimit", of("type", List.of("number", "null")),
                "hint", of("type", List.of("string", "null"))), List.of("rowLimit", "hint"), false);
        var json = schema(of("kind", of("const", "json"), "value", runtimeValue("#/properties/value"),
                "truncation", truncation), List.of("kind", "value"), false);
        return List.of(new Declaration(save, labels), new Declaration(delete, labels, new LabelSource(BUNDLE, IMPACT_KEY)),
                new Declaration(status, labels),
                new Declaration(trial("test", TEST_PATH, markdown), labels),
                new Declaration(trial("testExecute", TEST_EXECUTE_PATH, json), labels));
    }

    private static JSONObject trial(String name, String path, JSONObject result) {
        var input = schema(of("draft", PanelOperationSchemas.runtimeObject("#/properties/draft/additionalProperties"),
                "parameters", PanelOperationSchemas.runtimeObject("#/properties/parameters/additionalProperties"),
                "bindingId", key()), List.of("draft", "parameters"), false);
        return operation("metricViews." + name, name, "action", "read", false, of("source", "draft"), input, result)
                .fluentPut("readTarget", "optionalFormTarget")
                .fluentPut("request", of("path", path, "body", "call", "response", "ownerReceipt"));
    }

    private static JSONObject operation(String id, String name, String kind, String effect, boolean batch,
                                        JSONObject target, JSONObject input, JSONObject result) {
        return of("id", id, "objectType", TYPE, "labelKey", COPY + "operations." + name, "kind", kind,
                "effect", effect, "batch", batch, "target", target, "requiredManagement", List.of(),
                "inputSchema", input, "resultSchema", result);
    }

    private static JSONObject request(String path, String code, String failure) {
        return of("path", path, "failureCode", code, "failureKey", COPY + failure);
    }

    private static JSONObject schema(JSONObject properties, List<String> required, boolean additional) {
        return of("type", "object", "properties", properties, "additionalProperties", additional, "required", required, "$schema", SCHEMA);
    }

    private static JSONObject key() {
        return of("type", "string", "minLength", 1);
    }

    private static JSONObject publicationAccess() {
        return of("oneOf", List.of(
                schema(of("kind", of("const", "self")), List.of("kind"), false),
                schema(of("kind", of("const", "domain")), List.of("kind"), false),
                schema(of("kind", of("const", "policy"), "policyId", of("type", "string", "pattern", "\\S")),
                        List.of("kind", "policyId"), false)));
    }

    private static Object runtimeValue(String ref) {
        return PanelOperationSchemas.runtimeObject(ref).get("additionalProperties");
    }

    static String targetId(JSONObject target) {
        return target != null && "draft".equals(target.get("kind")) ? null : selectedId(target);
    }

    static String selectedId(JSONObject target) {
        if (target != null && "object".equals(target.get("kind")) && TYPE.equals(target.get("objectType"))
                && target.get("primaryKey") instanceof String id && !id.isEmpty()) {
            return id;
        }
        throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected a metric target");
    }

    static JSONObject deleteImpact(List<MetricView> metrics, String lang, References references,
            CoreAssetProductReferences products) {
        int bindings = metrics.stream().mapToInt(metric -> metric.getBindings().size()).sum();
        var objects = metrics.stream().map(metric ->
                of("target", of("objectType", TYPE, "primaryKey", metric.getId()), "label", metric.getName())).toList();
        var locale = Locale.forLanguageTag(lang);
        if (references.present()) {
            return CoreAssetDeleteImpact.referenced(text(locale, "panels.confirmation.deleteMetricViewReferencedImpact"),
                    objects, references, products, lang);
        }
        return CoreAssetDeleteImpact.impact(text(locale, IMPACT_KEY).replace("{bindings}", Integer.toString(bindings)), objects);
    }

    static JSONObject markdownDraft(JSONObject call) {
        var input = trialInput(call);
        var draft = input.getJSONObject("draft");
        var function = draft.getJSONObject("function");
        if (function == null) throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected the metric draft Function");
        var definitions = function.getJSONArray("parameters");
        if (definitions != null) {
            var values = input.getJSONObject("parameters");
            for (int index = 0; index < definitions.size(); index++) {
                var definition = definitions.getJSONObject(index);
                if (definition == null || !(definition.get("name") instanceof String name)) {
                    throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected a named parameter definition");
                }
                if (values.containsKey(name)) {
                    definition.put("value", values.get(name));
                    definitions.set(index, definition);
                }
            }
            function.put("parameters", definitions);
        }
        draft.put("function", function);
        return draft;
    }

    static JSONObject executionDraft(JSONObject call) {
        var input = trialInput(call);
        var request = of("metricView", input.getJSONObject("draft"), "param", input.getJSONObject("parameters"));
        if (input.containsKey("bindingId")) request.put("bindingId", input.get("bindingId"));
        return request;
    }

    private static JSONObject trialInput(JSONObject call) {
        if (call.get("target") != null) targetId(call.getJSONObject("target"));
        var input = call.getJSONObject("input");
        if (input == null || input.getJSONObject("draft") == null || input.getJSONObject("parameters") == null) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected a metric draft and parameter values");
        }
        return input;
    }

    static JSONObject saveReceipt(JSONObject reply, Locale locale) {
        if (reply.getBooleanValue("success")) {
            return of("kind", "success", "data", reply.get("data"));
        }
        String code = reply.getString("code");
        String message = reply.getString("message");
        if (message == null || message.isBlank()) message = text(locale, COPY + "saveFailed");
        boolean hasCode = code != null && !code.isBlank();
        var receipt = of("kind", hasCode ? "refusal" : "failure",
                "code", hasCode ? code : "METRIC_VIEW_SAVE_FAILED",
                "message", message);
        if (reply.get("errors") != null) receipt.put("errors", reply.get("errors"));
        return receipt;
    }

    static JSONObject trialFailure(JSONObject reply, String fallbackCode, Locale locale) {
        String code = reply.getString("code");
        String message = reply.getString("message");
        if (message == null || message.isBlank()) message = text(locale, COPY + "trialRefused");
        boolean hasCode = code != null && !code.isBlank();
        return of("kind", hasCode ? "refusal" : "failure",
                "code", hasCode ? code : fallbackCode,
                "message", message);
    }

    static String text(Locale locale, String key) {
        if ("zh".equals(locale.getLanguage())) {
            locale = "Hant".equals(locale.getScript()) || List.of("TW", "HK", "MO").contains(locale.getCountry())
                    ? Locale.TAIWAN : Locale.SIMPLIFIED_CHINESE;
        }
        return ResourceBundle.getBundle(BUNDLE, locale,
                ResourceBundle.Control.getNoFallbackControl(ResourceBundle.Control.FORMAT_PROPERTIES)).getString(key);
    }
}
