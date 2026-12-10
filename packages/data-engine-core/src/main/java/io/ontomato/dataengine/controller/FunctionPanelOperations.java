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
                new Declaration(delete(), text, new LabelSource(BUNDLE, DELETE_IMPACT)),
                new Declaration(reExplain(), text), new Declaration(explainDraft(), text));
    }

    private static JSONObject save() {
        var input = PanelOperationSchemas.formSaveInput();
        input.getJSONObject("properties").putAll(of("publicationAccess", of("anyOf", List.of(
                shape(of("kind", of("type", "string", "const", "domain")), List.of("kind"), false),
                shape(of("kind", of("type", "string", "const", "policy"), "policyId", KEY),
                        List.of("kind", "policyId"), false))), "explanationRef", KEY));
        return operation(TYPE + ".save", "save", "form.save", "write", DRAFT, input,
                schema(of("id", KEY), List.of("id"), true))
                .fluentPut("create", true)
                .fluentPut("formErrorKeys", of("draft", COPY + "draftId", "existing", COPY + "existingId"))
                .fluentPut("request", request(PATH + "/save", "FUNCTION_SAVE_FAILED", "saveFailed")
                        .fluentPut("body", "call").fluentPut("validationErrorStatus", 400))
                .fluentPut("result", of("objectTypes", List.of(TYPE),
                        "objects", List.of(of("from", "data.id", "objectType", TYPE))));
    }

    private static JSONObject delete() {
        return operation("functions.delete", "delete", "action", "write", SELECTED, EMPTY, EMPTY)
                .fluentPut("record", record())
                .fluentPut("request", request("/function/delete", "FUNCTION_DELETE_FAILED", "deleteFailed")
                        .fluentPut("targetField", "id"))
                .fluentPut("availability", of("kind", "refusal", "read", "deleteRefusal"))
                .fluentPut("impact", of("summaryKey", DELETE_IMPACT))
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
                                "interrupted", jobError("INTERRUPTED", "reExplainInterrupted"))))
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
                .fluentPut("request", of("path", PATH + "/explain-draft", "body", "call", "response", "readResult",
                        "httpErrors", "ownerCode"));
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

        String selectedId(List<String> allowedTypes) {
            if (!"object".equals(kind) || objectType == null || !allowedTypes.contains(objectType)
                    || primaryKey == null || primaryKey.isEmpty()) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid function panel target");
            }
            return primaryKey;
        }
    }

    record SaveInput(Map<String, Object> values, List<String> submittedFields,
            Map<String, Object> publicationAccess, String explanationRef) {}
    record SaveCall(Target target, SaveInput input) {}
    record DraftInput(Map<String, Object> draft, Map<String, Object> parameters) {}
    record ExplainCall(Target target, DraftInput input) {}

    static JSONObject idMismatch(boolean draft) {
        return badRequest("TARGET_ID_MISMATCH", draft ? "draftId" : "existingId");
    }

    static JSONObject filesRequired() {
        return explainError("FUNCTION_FILES_REQUIRED", text("filesRequired"));
    }

    static JSONObject explainRefusal(JSONObject reply) {
        String code = reply.getString("code");
        String message = reply.getString("message");
        return explainError(code == null ? EXPLAIN_REFUSED : code,
                message == null ? text("explainDraftRefused") : message);
    }

    static JSONObject explainError(String code, String message) {
        return of("error", of("code", code, "message", message));
    }

    private static JSONObject badRequest(String code, String message) {
        return of("success", false, "code", code, "message", text(message));
    }

    private static String text(String key) {
        return ResourceBundle.getBundle(BUNDLE, Locale.ENGLISH).getString(COPY + key);
    }

    static JSONObject saveBody(SaveInput input, String id) {
        var values = new JSONObject(input.values());
        if (id != null) values.put("id", id);
        if (input.submittedFields() != null) values.put("submittedFields", input.submittedFields());
        if (input.publicationAccess() != null) {
            var publication = new JSONObject(input.publicationAccess());
            if ("policy".equals(publication.get("kind"))) {
                String policyId = trim((String) publication.get("policyId"));
                if (policyId.isEmpty()) throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "policyId is required");
                publication.put("policyId", policyId);
            }
            values.put("publicationAccess", publication);
        }
        if (input.explanationRef() != null) values.put("explanationRef", input.explanationRef());
        if (values.get("explanationRef") == null || "".equals(values.get("explanationRef"))) values.remove("explanationRef");
        return values;
    }

    static JSONObject explainBody(ExplainCall call) {
        var draft = call.input().draft();
        boolean embedded = draft.get("function") instanceof Map<?, ?>;
        var function = embedded ? (Map<?, ?>) draft.get("function") : draft;
        var target = call.target();
        boolean selected = target != null && !target.draft();
        String id = selected ? target.selectedId(List.of(TYPE, METRIC))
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
