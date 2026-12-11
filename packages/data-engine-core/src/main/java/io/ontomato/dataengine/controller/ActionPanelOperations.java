package io.ontomato.dataengine.controller;

import static com.alibaba.fastjson2.JSONObject.of;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.Declaration;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.LabelSource;
import io.ontomato.dataengine.paneloperations.PanelOperationSchemas;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.ResourceBundle;

/** Workbench operations for the Action definition owner. */
public final class ActionPanelOperations {
    static final String TYPE = "platform:Action";
    static final String STATUS_INPUT = "setStatusInputDescription";
    static final String TRIAL_INPUT = "trialInputDescription";
    static final String DELETE_IMPACT_PATH = "/action/panel/delete/inspect";
    static final String PUBLISH_IMPACT = "/action/panel/setStatus/inspect";
    private static final String FUNCTION = "platform:Function";
    private static final String COPY = "panels.action.";
    private static final String CONFIRMATION = "panels.confirmation.";
    private static final String BUNDLE = "action_panel";
    private static final String DIALECT = "http://json-schema.org/draft-07/schema#";
    private static final JSONObject EMPTY = of("type", "object", "properties", of(),
            "additionalProperties", false, "$schema", DIALECT);
    private static final JSONObject SAVED_ID = of("type", "object",
            "properties", of("id", of("type", "string", "minLength", 1)),
            "required", List.of("id"), "additionalProperties", true, "$schema", DIALECT);
    private static final JSONObject DRAFT = of("source", "draft");
    private static final JSONObject SELECTED = of("source", "input", "input", "action");
    private static final JSONObject TARGET = of("from", "target");
    private static final JSONObject STATUS = of("type", "string",
            "enum", List.of(Action.STATUS_PENDING_REVIEW, Action.STATUS_PUBLISHED, Action.STATUS_UNUSED));
    private static final JSONObject STATUS_INPUT_SCHEMA = schema(
            of("status", new JSONObject(STATUS).fluentPut("description",
                    "Target publication status (PENDING_REVIEW, PUBLISHED, or UNUSED)")), List.of("status"), false);
    private static final JSONObject EMPTY_SAMPLE = of("objDatas", List.of(), "relDatas", List.of(), "vectorDatas", List.of());
    private static final JSONObject TRIAL_DEFAULTS = of("sample", EMPTY_SAMPLE, "parameters", of());
    private static final JSONObject UPLOAD = of("anyOf", List.of(of("type", "object",
            "properties", of("kind", of("type", "string", "const", "upload"), "uploadId", of("type", "string", "format", "uuid")),
            "required", List.of("kind", "uploadId"), "additionalProperties", false)));
    private static final JSONObject NULLABLE_UPLOAD = of("anyOf", List.of(UPLOAD, of("type", "null")));

    private ActionPanelOperations() {}

    public static List<Declaration> declarations() {
        var labels = new LabelSource(BUNDLE, COPY);
        var confirmation = new LabelSource(BUNDLE, CONFIRMATION);
        return List.of(new Declaration(save(), labels), new Declaration(delete(), labels, confirmation),
                new Declaration(setStatus(), labels, confirmation), new Declaration(trial(), labels),
                new Declaration(reExplain(), labels), new Declaration(sandbox(), labels, BusinessConfigController.sandboxPermissionPanelCopy()));
    }

    private static JSONObject save() {
        return operation(TYPE + ".save", "save", "form.save", DRAFT, PanelOperationSchemas.formSaveInput(), SAVED_ID)
                .fluentPut("create", true)
                .fluentPut("requiredManagement", io.ontomato.dataengine.service.authorization.ObjectSave.ACTION)
                .fluentPut("formErrorKeys", of("draft", COPY + "draftIdPresent", "existing", COPY + "targetIdMismatch"))
                .fluentPut("request", request("/action/save", "ACTION_SAVE_FAILED", "saveFailed"))
                .fluentPut("result", of("objects", List.of(of("from", "data.id", "objectType", TYPE)),
                        "objectTypes", List.of(TYPE, FUNCTION)));
    }

    private static JSONObject delete() {
        return operation("actions.delete", "delete", "action", SELECTED, EMPTY, EMPTY)
                .fluentPut("record", record())
                .fluentPut("request", request("/action/delete", "ACTION_DELETE_FAILED", "deleteFailed")
                        .fluentPut("targetField", "id"))
                .fluentPut("availability", of("kind", "refusal", "read", "deleteRefusal"))
                .fluentPut("impact", request(DELETE_IMPACT_PATH, "ACTION_UNAVAILABLE", "targetReadFailed")
                        .fluentPut("fromOwner", true).fluentPut("httpErrors", "ownerRecord"))
                .fluentPut("doneKey", COPY + "deleted")
                .fluentPut("result", of("fields", List.of(), "objects", List.of(TARGET),
                        "objectTypes", List.of(TYPE, FUNCTION), "removed", List.of(TARGET)));
    }

    private static JSONObject setStatus() {
        return operation("actions.setStatus", "setStatus", "action", SELECTED, STATUS_INPUT_SCHEMA, SAVED_ID)
                .fluentPut("batch", true)
                .fluentPut("record", record())
                .fluentPut("inputForm", of("scope", "shared", "read", STATUS_INPUT))
                .fluentPut("impact", request(PUBLISH_IMPACT, "ACTION_READ_FAILED", "readFailed")
                        .fluentPut("whenInput", of("field", "status", "equals", Action.STATUS_PUBLISHED))
                        .fluentPut("fromOwner", true).fluentPut("failureStatus", 500).fluentPut("ownerRefusalCode", true))
                .fluentPut("request", request("/action/setStatus", "ACTION_STATUS_FAILED", "statusFailed")
                        .fluentPut("batch", of("groupBy", "status", "idsField", "ids")))
                .fluentPut("result", of("objects", List.of(of("from", "data.id", "objectType", TYPE)), "objectTypes", List.of(TYPE)));
    }

    private static JSONObject trial() {
        var input = schema(of(
                "sample", of("anyOf", List.of(type("string"),
                        PanelOperationSchemas.runtimeObject("#/properties/sample/anyOf/1/additionalProperties")), "default", EMPTY_SAMPLE),
                "parameters", of("$ref", "#/properties/sample", "default", of()),
                "files", of("type", "object", "additionalProperties", NULLABLE_UPLOAD, "propertyNames", of("minLength", 1))),
                List.of(), false);
        var result = of("trialId", type("string"), "actionId", type("string"), "digest", type("string"),
                "status", of("type", "string", "enum", List.of("PASSED", "FAILED")), "passed", type("boolean"),
                "result", of("type", List.of("string", "null")), "error", of("type", List.of("string", "null")),
                "spendTime", type("number"), "testedAt", type("string"),
                "trialStatus", of("type", "string", "enum", List.of("passed", "failed")), "trialStatusLabel", type("string"));
        var requiredResult = List.copyOf(result.keySet());
        result.put("errorCode", of("type", List.of("string", "null")));
        result.put("errorParams", PanelOperationSchemas.runtimeObject("#/properties/errorParams/additionalProperties"));
        result.put("technicalDetail", of("type", List.of("string", "null")));
        result.put("userMessage", of("type", List.of("string", "null")));
        return operation("actions.trial", "trial", "action", SELECTED, input, schema(result, requiredResult, false))
                .fluentPut("record", record())
                .fluentPut("inputForm", of("scope", "target", "read", TRIAL_INPUT))
                .fluentPut("localInputSchema", trialDisplay())
                .fluentPut("fields", of("sample", trialText("sample")))
                .fluentPut("request", request("/action/trial", "ACTION_TRIAL_FAILED", "trialFailed")
                        .fluentPut("targetField", "id").fluentPut("inputDefaults", TRIAL_DEFAULTS)
                        .fluentPut("multipart", of("field", "files", "part", "file", "map", "fileMap",
                                "jsonFields", List.of("sample", "parameters"),
                                "invalidJson", of("code", "ACTION_TRIAL_INVALID", "messageKey", COPY + "trial.invalidJson"))))
                .fluentPut("result", targetResult(List.of(TYPE)));
    }

    private static JSONObject reExplain() {
        var error = of("id", type("string"), "name", type("string"), "operation", type("string"), "message", type("string"));
        var result = schema(of("jobId", of("type", "string", "minLength", 1), "status", of("type", "string", "minLength", 1),
                "succeeded", type("number"), "failed", type("number"),
                "failures", of("type", "array", "items", of("type", "object", "properties", error, "additionalProperties", true))),
                List.of("jobId", "status"), true);
        return operation("actions.reExplain", "reExplain", "action", SELECTED,
                schema(of("missingOnly", type("boolean")), List.of(), false), result)
                .fluentPut("record", record())
                .fluentPut("request", request("/action/re-explain", "ACTION_RE_EXPLAIN_FAILED", "reExplainFailed")
                        .fluentPut("targetArrayField", "ids").fluentPut("defaults", of("missingOnly", false))
                        .fluentPut("job", "reExplain")
                        .fluentPut("jobErrors", of("timeout", jobError("TIMEOUT", "reExplainTimeout"),
                                "failed", jobError("FAILED", "reExplainJobFailed"),
                                "interrupted", jobError("INTERRUPTED", "reExplainInterrupted"))))
                .fluentPut("result", targetResult(List.of(TYPE, FUNCTION)));
    }

    private static JSONObject sandbox() {
        var capability = of("status", of("type", "string", "enum", List.of("passed", "failed", "unsupported", "unchecked")),
                "supported", type("boolean"), "canCreateAndDrop", type("boolean"),
                "reason", type("string"), "probeNote", type("string"),
                "details", PanelOperationSchemas.runtimeObject("#/properties/sandboxCapability/properties/details/additionalProperties"));
        var result = schema(of("sandboxCapability", of("type", "object", "properties", capability,
                "required", List.copyOf(capability.keySet()), "additionalProperties", false)), List.of("sandboxCapability"), false);
        return operation("actions.checkSandboxPermission", "checkSandboxPermission", "action", of("source", "none"), EMPTY, result)
                .fluentPut("requiredManagement", BusinessConfigController.CONNECTIONS_PROBE)
                .fluentPut("request", of("path", "/businessConfig/checkSandboxPermission", "failureCode", "SANDBOX_CHECK_FAILED",
                        "failureKey", BusinessConfigController.SANDBOX_CHECK_FAILURE,
                        "httpRefusal", of("status", 403, "code", "SANDBOX_CHECK_FORBIDDEN",
                                "messageKey", COPY + "sandbox.checkForbidden")))
                .fluentPut("result", of("objects", List.of(), "objectTypes", List.of(TYPE, "platform:DataAdapterConfig")));
    }

    static JSONObject statusInputDescription(JSONObject form) {
        for (Object item : form.getJSONArray("fields")) {
            var field = JSONObject.from(item);
            if (!"/status".equals(field.getString("path"))) continue;
            var control = field.getJSONObject("control");
            var status = new JSONObject(STATUS).fluentPut("title", field.getString("label"));
            var help = field.getString("help");
            if (help != null && !help.isEmpty()) status.put("description", help);
            status.put("oneOf", control.getJSONArray("options").toJavaList(JSONObject.class).stream()
                    .map(option -> of("const", option.get("value"), "title", option.getString("label"))).toList());
            return of("inputSchema", schema(of("status", status), List.of("status"), false));
        }
        throw new IllegalStateException("The Action definition form must describe /status as a select");
    }

    static JSONObject trialInputDescription(List<Parameter> parameters, long maxFileBytes, String language) {
        var properties = of();
        var rootRequired = new ArrayList<String>();
        var paramProps = of();
        var paramRequired = new ArrayList<String>();
        var files = of();
        var uploads = new ArrayList<JSONObject>();
        for (var parameter : parameters) {
            if (parameter == null || parameter.getName() == null || parameter.getName().isBlank()) continue;
            String name = parameter.getName();
            String description = parameter.getDescription();
            if (Parameter.TYPE_FILE.equals(parameter.getType())) {
                var file = new JSONObject(NULLABLE_UPLOAD).fluentPut("title", name);
                if (description != null && !description.isBlank()) file.put("description", description.trim());
                files.put(name, file);
                uploads.add(of("input", "/files/" + name.replace("~", "~0").replace("/", "~1"), "maxBytes", maxFileBytes));
                continue;
            }
            paramProps.put(name, trialParameterSchema(parameter.getType(), name, description, language));
            paramRequired.add(name);
        }
        if (!paramProps.isEmpty()) {
            var paramsSchema = of("type", "object", "properties", paramProps, "additionalProperties", false);
            if (!paramRequired.isEmpty()) {
                paramsSchema.put("required", paramRequired);
                rootRequired.add("parameters");
            }
            properties.put("parameters", paramsSchema);
        }
        if (!uploads.isEmpty()) {
            properties.put("files", of("type", "object", "properties", files, "additionalProperties", false));
        }
        properties.put("sample", of(
                "type", "string",
                "format", "textarea",
                "contentMediaType", "application/json",
                "title", text(language, COPY + "trial.sampleTitle"),
                "description", text(language, COPY + "trial.sampleHelp"),
                "x-collapsible", true));
        var input = of(
                "type", "object",
                "description", text(language, COPY + "trial.purpose"),
                "properties", properties,
                "additionalProperties", false);
        if (!rootRequired.isEmpty()) input.put("required", rootRequired);
        var description = of("inputSchema", input);
        if (!uploads.isEmpty()) {
            description.put("uploads", uploads);
        }
        return description;
    }

    private static JSONObject trialParameterSchema(String paramType, String name, String description, String language) {
        JSONObject field = switch (paramType == null ? Parameter.TYPE_STRING : paramType) {
            case Parameter.TYPE_NUMBER -> of("type", "number");
            case Parameter.TYPE_TIME -> of("type", "string", "format", "date-time",
                    "examples", List.of("2026-12-11T10:00:00Z"));
            case Parameter.TYPE_STRING_ARRAY -> of("type", "array", "items", type("string"),
                    "examples", List.of(text(language, COPY + "trial.arrayPlaceholder")));
            case Parameter.TYPE_NUMBER_ARRAY -> of("type", "array", "items", type("number"),
                    "examples", List.of(text(language, COPY + "trial.numberArrayPlaceholder")));
            case Parameter.TYPE_TIME_ARRAY -> of("type", "array", "items", of("type", "string", "format", "date-time"),
                    "examples", List.of("2026-12-11T10:00:00Z"));
            case Parameter.TYPE_ONTOOBJ -> of("type", "object", "examples", List.of("{\"id\": \"1\"}"));
            case Parameter.TYPE_DATASET -> of("type", "array", "items", type("object"),
                    "examples", List.of("[{\"id\": \"1\"}]"));
            default -> of("type", "string");
        };
        field.put("title", name);
        if (description != null && !description.isBlank()) {
            field.put("description", description.trim());
        }
        return field;
    }

    private static JSONObject trialDisplay() {
        return of("type", "object", "properties", of(
                "sample", of("type", "string", "format", "textarea", "contentMediaType", "application/json", "x-collapsible", true)),
                "additionalProperties", false);
    }

    private static JSONObject trialText(String field) {
        return of("titleKey", COPY + "trial." + field + "Title", "descriptionKey", COPY + "trial." + field + "Help");
    }

    static String deleteImpactText(String lang, boolean referenced) {
        return text(lang, CONFIRMATION + (referenced ? "deleteActionReferencedImpact" : "deleteActionImpact"));
    }

    static String publishImpactText(String language) {
        return text(language, CONFIRMATION + "publishActionImpact");
    }

    private static String text(String language, String key) {
        var locale = Locale.forLanguageTag(language);
        if ("zh".equals(locale.getLanguage())) {
            locale = "Hant".equals(locale.getScript()) || List.of("TW", "HK", "MO").contains(locale.getCountry())
                    ? Locale.TAIWAN : Locale.SIMPLIFIED_CHINESE;
        }
        return ResourceBundle.getBundle(BUNDLE, locale,
                ResourceBundle.Control.getNoFallbackControl(ResourceBundle.Control.FORMAT_PROPERTIES)).getString(key);
    }

    private static JSONObject type(String type) {
        return of("type", type);
    }

    private static JSONObject schema(JSONObject properties, List<String> required, boolean additional) {
        var shape = of("type", "object", "properties", properties, "additionalProperties", additional, "$schema", DIALECT);
        if (!required.isEmpty()) shape.put("required", required);
        return shape;
    }

    private static JSONObject targetResult(List<String> types) {
        return of("objects", List.of(TARGET), "objectTypes", types);
    }

    private static JSONObject jobError(String code, String key) {
        return of("code", "ACTION_REEXPLAIN_" + code, "messageKey", COPY + key);
    }

    private static JSONObject operation(String id, String verb, String kind, JSONObject target,
                                        JSONObject input, JSONObject result) {
        return of("id", id, "objectType", TYPE, "labelKey", COPY + "operations." + verb,
                "kind", kind, "effect", "write", "batch", false, "target", target, "requiredManagement", List.of(),
                "inputSchema", input, "resultSchema", result);
    }

    private static JSONObject request(String path, String code, String failure) {
        return of("path", path, "failureCode", code, "failureKey", COPY + failure);
    }

    private static JSONObject record() {
        return request("/action/queryById", "ACTION_UNAVAILABLE", "targetReadFailed").fluentPut("labelField", "name");
    }
}
