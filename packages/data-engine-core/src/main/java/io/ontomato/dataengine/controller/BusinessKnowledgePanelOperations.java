package io.ontomato.dataengine.controller;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.Declaration;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.LabelSource;
import io.ontomato.dataengine.paneloperations.PanelOperationSchemas;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.ResourceBundle;
import java.util.regex.Pattern;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

import static com.alibaba.fastjson2.JSONObject.of;

final class BusinessKnowledgePanelOperations {
    static final String PATH = "/internal/panel/business-knowledge";
    static final String REFUSAL_READ = "approvalRefusals";
    static final String EDIT_PATH = "/admin/editBussinessKnowledge";
    static final String DELETE_PATH = "/admin/delBussinessKnowledge";
    static final String COPY_BUNDLE = "business_knowledge_panel";
    static final String COPY = "panels.knowledge.";
    static final String DELETE_IMPACT = "panels.confirmation.deleteKnowledgeImpact";
    static final String APPROVE = "knowledge.approve";
    static final String DELETE = "knowledge.delete";
    static final String SAVE_REFUSED = "KNOWLEDGE_SAVE_REFUSED";
    static final String APPROVE_REFUSED = "KNOWLEDGE_APPROVE_REFUSED";
    static final String DELETE_REFUSED = "KNOWLEDGE_DELETE_REFUSED";
    static final String UNAVAILABLE = "KNOWLEDGE_UNAVAILABLE";
    private static final String TYPE = BussinessKnowledgeForm.OBJECT_TYPE;
    private static final String SCHEMA = "http://json-schema.org/draft-07/schema#";
    private static final Pattern POINTER = Pattern.compile("^(?:/(?:[^~/]|~[01])*)+$");

    private BusinessKnowledgePanelOperations() {}

    static List<Declaration> declarations() {
        var selected = of("source", "input", "input", "knowledge");
        var record = of("path", PATH + "/record", "failureCode", UNAVAILABLE, "failureKey", COPY + "readUnavailable",
                "allowEmptyLabel", true, "httpErrors", "ownerRead");
        var target = of("from", "target");
        var save = operation(TYPE + ".save", "save", "form.save", false, of("source", "draft"), PanelOperationSchemas.formSaveInput(),
                schema(of("id", of("type", "string", "minLength", 1)), true))
                .fluentPut("create", true)
                .fluentPut("request", request(PATH + "/save", SAVE_REFUSED, "saveRefused")
                        .fluentPut("body", "call").fluentPut("validationErrorStatus", 400))
                .fluentPut("result", of("objectTypes", List.of(TYPE), "objects",
                        List.of(of("from", "target", "optional", true),
                                of("from", "data.id", "objectType", TYPE, "optional", true))));
        var empty = schema(of(), false);
        var approve = operation(APPROVE, "approve", "action", true, selected, empty, empty)
                .fluentPut("record", record)
                .fluentPut("availability", of("kind", "refusals", "read", REFUSAL_READ))
                .fluentPut("doneKey", COPY + "approved")
                .fluentPut("request", request(EDIT_PATH, APPROVE_REFUSED, "approveRefused")
                        .fluentPut("refusalCode", APPROVE_REFUSED)
                        .fluentPut("prepare", of("path", PATH + "/prepare-approval",
                                "failureCode", UNAVAILABLE, "failureKey", COPY + "readUnavailable", "httpErrors", "ownerRead")))
                .fluentPut("result", of("value", of(), "objects", List.of(target), "objectTypes", List.of(TYPE)));
        var delete = operation(DELETE, "delete", "action", true, selected, empty, empty)
                .fluentPut("record", record)
                .fluentPut("doneKey", COPY + "deleted")
                .fluentPut("impact", of("fromOwner", true, "path", PATH + "/inspect-delete",
                        "failureCode", UNAVAILABLE, "failureKey", COPY + "readUnavailable", "failureStatus", 404,
                        "httpErrors", "ownerRead"))
                .fluentPut("request", request(DELETE_PATH, DELETE_REFUSED, "deleteRefused")
                        .fluentPut("targetField", "knowledgeID").fluentPut("refusalCode", DELETE_REFUSED))
                .fluentPut("result", of("value", of(), "objects", List.of(target), "objectTypes", List.of(TYPE), "removed", List.of(target)));
        var labels = new LabelSource(COPY_BUNDLE, COPY);
        return List.of(new Declaration(save, labels), new Declaration(approve, labels),
                new Declaration(delete, labels, new LabelSource(COPY_BUNDLE, DELETE_IMPACT)));
    }

    private static JSONObject operation(String id, String label, String kind, boolean batch, JSONObject target,
            JSONObject input, JSONObject output) {
        return of("id", id, "objectType", TYPE, "labelKey", COPY + label, "kind", kind, "effect", "write",
                "target", target, "batch", batch, "requiredManagement", AdminController.Operations.KNOWLEDGE_CHANGE,
                "inputSchema", input, "resultSchema", output);
    }

    private static JSONObject schema(JSONObject properties, boolean extra) {
        return of("type", "object", "properties", properties, "additionalProperties", extra, "$schema", SCHEMA);
    }

    private static JSONObject request(String path, String code, String failure) {
        return of("path", path, "failureCode", code, "failureKey", COPY + failure);
    }

    static String text(Locale locale, String key) {
        return ResourceBundle.getBundle(COPY_BUNDLE, locale,
                ResourceBundle.Control.getNoFallbackControl(ResourceBundle.Control.FORMAT_PROPERTIES)).getString(key);
    }

    static ResponseStatusException invalidInput(String field) {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST,
                text(LocaleContextHolder.getLocale(), "BusinessKnowledge.panel.input." + field));
    }

    static String outsideDomain(Locale locale, String id) {
        return text(locale, COPY + "outsideDomain").replace("{id}", id);
    }

    static String approvalRefusal(Locale locale, Integer status) {
        if (status == null) return text(locale, COPY + "notFound");
        return status == 1 ? text(locale, COPY + "alreadyApproved") : null;
    }

    record Target(String kind, String objectType, String primaryKey) {
        boolean draft() {
            return "draft".equals(kind);
        }

        String selectedId() {
            if (!"object".equals(kind) || !BussinessKnowledgeForm.OBJECT_TYPE.equals(objectType)
                    || primaryKey == null || primaryKey.isEmpty()) {
                throw invalidInput("target");
            }
            return primaryKey;
        }
    }

    record Submission(Map<String, Object> values, List<String> submittedFields) {}

    record SaveCall(Target target, Submission input) {}
    record SelectedCall(Target target) {}
    record SelectedCalls(List<SelectedCall> calls) {
        List<String> ids() {
            if (calls == null || calls.isEmpty() || calls.stream().anyMatch(call -> call == null || call.target() == null))
                throw invalidInput("calls");
            return calls.stream().map(call -> call.target().selectedId()).toList();
        }
    }

    static JSONObject submittedValues(Submission input) {
        if (input == null || input.values() == null)
            throw invalidInput("values");
        var values = new JSONObject(input.values());
        if (input.submittedFields() != null) {
            var fields = new HashSet<String>();
            for (String path : input.submittedFields()) {
                if (path == null || !POINTER.matcher(path).matches())
                    throw invalidInput("submittedFields");
                int next = path.indexOf('/', 1);
                fields.add((next == -1 ? path.substring(1) : path.substring(1, next)).replace("~1", "/").replace("~0", "~"));
            }
            values.keySet().retainAll(fields);
        }
        return values;
    }

    static JSONObject approvalValues(JSONObject entry) {
        var values = new JSONObject(entry).fluentPut("status", 1);
        if (values.get("knowledgeTags") == null) values.put("knowledgeTags", List.of());
        return values;
    }

    static JSONObject refusal(String code, String message) {
        return JSONObject.of("success", false, "code", code, "message", message);
    }

    static JSONObject writeReceipt(JSONObject reply, String code) {
        if (!reply.getBooleanValue("success")) {
            reply.putIfAbsent("code", code);
            return reply;
        }
        reply.putIfAbsent("data", of());
        return reply;
    }
}
