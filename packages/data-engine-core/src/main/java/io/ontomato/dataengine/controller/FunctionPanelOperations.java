package io.ontomato.dataengine.controller;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.Declaration;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.LabelSource;
import io.ontomato.dataengine.paneloperations.PanelOperationSchemas;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.ResourceBundle;
import java.util.regex.Pattern;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

import static com.alibaba.fastjson2.JSONObject.of;

final class FunctionPanelOperations {
    static final String PATH = "/internal/panel/function";
    static final String DELETE_IMPACT_PATH = PATH + "/delete/inspect";
    static final String TYPE = "platform:Function";
    private static final String METRIC = "platform:MetricView";
    private static final String BUNDLE = "function_panel";
    private static final String COPY = "panels.function.";
    private static final String DELETE_IMPACT = "panels.confirmation.deleteFunctionImpact";
    private static final String EXPLAIN_REFUSED = "FUNCTION_EXPLAIN_DRAFT_REFUSED";
    private static final String DIALECT = "http://json-schema.org/draft-07/schema#";
    private static final JSONObject DRAFT = of("source", "draft");
    private static final JSONObject SELECTED = of("source", "input", "input", "function");
    private static final JSONObject TARGET = of("from", "target");
    private static final JSONObject STRING = of("type", "string");
    private static final JSONObject KEY = of("type", "string", "minLength", 1);
    private static final JSONObject NUMBER = of("type", "number");
    private static final JSONObject EMPTY = schema(of(), List.of(), false);
    // Match the whitespace recognized by the panel input's String.trim().
    private static final Pattern WHITESPACE = Pattern.compile(
            "^[\\p{Z}\\t\\n\\r\\f\\x0B\\x{FEFF}]+|[\\p{Z}\\t\\n\\r\\f\\x0B\\x{FEFF}]+$");

    private FunctionPanelOperations() {}

    static List<Declaration> declarations() {
        var text = new LabelSource(BUNDLE, COPY);
        return List.of(new Declaration(save(), text),
                new Declaration(delete(), text),
                new Declaration(reExplain(), text), new Declaration(explainDraft(), text));
    }

    private static JSONObject save() {
        var input = PanelOperationSchemas.formSaveInput();
        input.getJSONObject("properties").putAll(of("publish", of("type", "boolean"),
                "publicationAccess", of("anyOf", List.of(
                        shape(of("kind", of("type", "string", "const", "self")), List.of("kind"), false),
                        shape(of("kind", of("type", "string", "const", "domain")), List.of("kind"), false),
                        shape(of("kind", of("type", "string", "const", "policy"), "policyId", KEY),
                                List.of("kind", "policyId"), false))),
                "explanationRef", KEY));
        return operation(TYPE + ".save", "save", "form.save", "write", DRAFT, input,
                schema(of("id", KEY), List.of("id"), true))
                .fluentPut("create", true)
                .fluentPut("trimInput", List.of("/publicationAccess/policyId"))
                .fluentPut("formErrorKeys", of("draft", COPY + "draftId", "existing", COPY + "existingId"))
                .fluentPut("request", of("path", PATH + "/save", "body", "call", "response", "ownerReceipt"))
                .fluentPut("result", of("objectTypes", List.of(TYPE),
                        "objects", List.of(of("from", "data.id", "objectType", TYPE))));
    }

    private static JSONObject delete() {
        return operation("functions.delete", "delete", "action", "write", SELECTED, EMPTY, EMPTY)
                .fluentPut("record", record())
                .fluentPut("request", request("/function/delete", "FUNCTION_DELETE_FAILED", "deleteFailed")
                        .fluentPut("targetField", "id"))
                .fluentPut("availability", of("kind", "refusal", "read", "deleteRefusal"))
                .fluentPut("impact", request(DELETE_IMPACT_PATH, "FUNCTION_UNAVAILABLE", "readUnavailable")
                        .fluentPut("fromOwner", true).fluentPut("httpErrors", "ownerRecord"))
                .fluentPut("doneKey", COPY + "deleted")
                .fluentPut("result", of("value", of(), "objects", List.of(TARGET),
                        "objectTypes", List.of(TYPE), "removed", List.of(TARGET)));
    }

    private static JSONObject reExplain() {
        var failure = shape(of("id", STRING, "name", STRING, "operation", STRING, "message", STRING), List.of(), true);
        var result = schema(of("jobId", KEY, "status", KEY, "succeeded", NUMBER, "failed", NUMBER,
                "failures", of("type", "array", "items", failure)), List.of("jobId", "status"), true);
        return operation("functions.reExplain", "reExplain", "action", "write", SELECTED,
                schema(of("missingOnly", of("type", "boolean")), List.of(), false), result)
                .fluentPut("record", record())
                .fluentPut("request", request("/function/reExplain", "FUNCTION_RE_EXPLAIN_FAILED", "reExplainFailed")
                        .fluentPut("targetArrayField", "ids").fluentPut("defaults", of("missingOnly", false))
                        .fluentPut("job", "reExplain")
                        .fluentPut("jobErrors", of("timeout", jobError("TIMEOUT", "reExplainTimeout"),
                                "failed", jobError("FAILED", "reExplainJobFailed"),
                                "interrupted", jobError("INTERRUPTED", "reExplainInterrupted"),
                                "preferTargetFailure", true)))
                .fluentPut("result", of("objects", List.of(TARGET), "objectTypes", List.of(TYPE, METRIC)));
    }

    private static JSONObject explainDraft() {
        var input = schema(of("draft", PanelOperationSchemas.runtimeObject("#/properties/draft/additionalProperties"),
                "parameters", of("$ref", "#/properties/draft"), "bindingId", KEY), List.of("draft", "parameters"), false);
        var value = PanelOperationSchemas.runtimeObject("#/properties/value").getJSONObject("additionalProperties");
        var nullableNumber = of("type", List.of("number", "null"));
        var nullableString = of("type", List.of("string", "null"));
        var truncation = shape(of("rowLimit", nullableNumber, "hint", nullableString),
                List.of("rowLimit", "hint"), false);
        var result = schema(of("kind", of("type", "string", "const", "json"), "value", value, "message", KEY,
                "truncation", truncation), List.of("kind", "value"), false);
        return operation("functions.explainDraft", "explainDraft", "action", "read", DRAFT, input, result)
                .fluentPut("readTarget", "optionalFormTarget")
                .fluentPut("targetTypes", of("platformTypes", List.of(TYPE, METRIC)))
                .fluentPut("request", of("path", PATH + "/explain-draft", "body", "call", "response", "ownerReceipt"));
    }

    private static JSONObject operation(String id, String label, String kind, String effect,
            JSONObject target, JSONObject input, JSONObject result) {
        return of("id", id, "objectType", TYPE, "labelKey", COPY + "operations." + label,
                "kind", kind, "effect", effect, "batch", false, "target", target, "permission", List.of(),
                "inputSchema", input, "resultSchema", result);
    }

    private static JSONObject record() {
        return request("/function/queryById", "FUNCTION_UNAVAILABLE", "readUnavailable")
                .fluentPut("labelField", "name").fluentPut("allowEmptyLabel", true);
    }

    private static JSONObject request(String path, String code, String message) {
        return of("path", path, "failureCode", code, "failureKey", COPY + message);
    }

    private static JSONObject jobError(String code, String message) {
        return of("code", "FUNCTION_REEXPLAIN_" + code, "messageKey", COPY + message);
    }

    private static JSONObject schema(JSONObject properties, List<String> required, boolean additional) {
        return shape(properties, required, additional).fluentPut("$schema", DIALECT);
    }

    private static JSONObject shape(JSONObject properties, List<String> required, boolean additional) {
        var result = of("type", "object", "properties", properties, "additionalProperties", additional);
        if (!required.isEmpty()) result.put("required", required);
        return result;
    }

    record Target(String kind, String objectType, String primaryKey) {
        boolean draft() {
            return "draft".equals(kind);
        }

        String selectedId(List<String> allowedTypes, Locale locale) {
            if (!"object".equals(kind) || objectType == null || !allowedTypes.contains(objectType)
                    || primaryKey == null || primaryKey.isEmpty()) {
                throw invalidInput(locale, "invalidTarget");
            }
            return primaryKey;
        }
    }

    record SaveInput(Map<String, Object> values, List<String> submittedFields, Boolean publish,
            Map<String, Object> publicationAccess, String explanationRef) {}
    record SaveCall(Target target, SaveInput input) {}
    record DraftInput(Map<String, Object> draft, Map<String, Object> parameters) {}
    record ExplainCall(Target target, DraftInput input) {}

    static ResponseStatusException invalidInput(Locale locale, String key) {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST, text(locale, key));
    }

    static JSONObject idMismatch(boolean draft, Locale locale) {
        return of("kind", "refusal", "code", "TARGET_ID_MISMATCH",
                "message", text(locale, draft ? "draftId" : "existingId"));
    }

    static JSONObject saveReceipt(JSONObject reply, Locale locale) {
        if (reply.getBooleanValue("success")) {
            return of("kind", "success", "data", reply.get("data"));
        }
        String code = reply.getString("code");
        String message = reply.getString("message");
        if (message == null || message.isBlank()) message = text(locale, "saveFailed");
        boolean hasCode = code != null && !code.isBlank();
        var receipt = of("kind", hasCode ? "refusal" : "failure",
                "code", hasCode ? code : "FUNCTION_SAVE_FAILED",
                "message", message);
        if (reply.get("errors") != null) receipt.put("errors", reply.get("errors"));
        return receipt;
    }

    static JSONObject explainRefusal(JSONObject reply, Locale locale) {
        String code = reply.getString("code");
        String message = reply.getString("message");
        boolean hasCode = code != null && !code.isBlank();
        return of("kind", hasCode ? "refusal" : "failure",
                "code", hasCode ? code : EXPLAIN_REFUSED,
                "message", message == null || message.isBlank() ? text(locale, "explainDraftRefused") : message);
    }

    static JSONObject receiptError(String kind, String code, String message) {
        return of("kind", kind, "code", code, "message", message);
    }

    static JSONObject explainError(String kind, String code, Locale locale, String key) {
        return receiptError(kind, code, text(locale, key));
    }

    static String deleteImpactText(String lang, boolean referenced) {
        return bundleText(Locale.forLanguageTag(lang), referenced ? "panels.confirmation.deleteFunctionReferencedImpact" : DELETE_IMPACT);
    }

    static String text(Locale locale, String key) {
        return bundleText(locale, COPY + key);
    }

    private static String bundleText(Locale locale, String key) {
        if ("zh".equals(locale.getLanguage())) {
            locale = "Hant".equals(locale.getScript()) || List.of("TW", "HK", "MO").contains(locale.getCountry())
                    ? Locale.TAIWAN : Locale.SIMPLIFIED_CHINESE;
        }
        return ResourceBundle.getBundle(BUNDLE, locale,
                ResourceBundle.Control.getNoFallbackControl(ResourceBundle.Control.FORMAT_PROPERTIES)).getString(key);
    }

    static JSONObject saveBody(SaveInput input, String id, Locale locale) {
        var values = new JSONObject(input.values());
        if (id != null) values.put("id", id);
        if (input.submittedFields() != null) values.put("submittedFields", input.submittedFields());
        if (Boolean.TRUE.equals(input.publish())) values.put("publish", true);
        if (input.publicationAccess() != null) {
            var publication = new JSONObject(input.publicationAccess());
            if ("policy".equals(publication.get("kind"))) {
                String policyId = publication.get("policyId") instanceof String value ? trim(value) : "";
                if (policyId.isEmpty()) throw invalidInput(locale, "policyIdRequired");
                publication.put("policyId", policyId);
            }
            values.put("publicationAccess", publication);
        }
        if (input.explanationRef() != null) values.put("explanationRef", input.explanationRef());
        if (values.get("explanationRef") == null || "".equals(values.get("explanationRef"))) values.remove("explanationRef");
        return values;
    }

    static JSONObject explainBody(ExplainCall call, Locale locale) {
        var draft = call.input().draft();
        boolean embedded = draft.get("function") instanceof Map<?, ?>;
        var function = embedded ? (Map<?, ?>) draft.get("function") : draft;
        var target = call.target();
        boolean selected = target != null && !target.draft();
        String id = selected ? target.selectedId(List.of(TYPE, METRIC), locale)
                : draft.get("id") instanceof String draftId && !draftId.isEmpty() ? draftId : null;
        boolean metric = selected ? METRIC.equals(target.objectType()) : embedded;
        String operation = function.get("operation") instanceof String op && !trim(op).isEmpty()
                ? op : Function.OPERATION_READ;
        if (!(function.get("files") instanceof List<?> files) || files.isEmpty()
                || !files.stream().allMatch(FunctionPanelOperations::isDraftFile)) return null;
        var parameters = function.get("parameters") instanceof List<?> list ? list : List.of();
        var ownerTarget = of("kind", metric ? "metric" : "function");
        if (id != null) ownerTarget.put("id", id);
        var body = of("target", ownerTarget, "operation", operation, "files", files, "parameters", parameters);
        if (function.get("returnDef") instanceof Map<?, ?> returnDef
                && returnDef.get("columnLabels") instanceof Map<?, ?> columnLabels) body.put("columnLabels", columnLabels);
        return body;
    }

    private static boolean isDraftFile(Object candidate) {
        return candidate instanceof Map<?, ?> file && file.size() == 2
                && file.get("path") instanceof String path && !path.isEmpty()
                && file.get("content") instanceof String;
    }

    private static String trim(String value) {
        return WHITESPACE.matcher(value).replaceAll("");
    }
}
