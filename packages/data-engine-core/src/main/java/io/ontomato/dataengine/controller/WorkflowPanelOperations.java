package io.ontomato.dataengine.controller;

import static com.alibaba.fastjson2.JSONObject.of;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.Declaration;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.LabelSource;
import io.ontomato.dataengine.paneloperations.PanelOperationSchemas;
import java.util.List;
import java.util.Locale;
import java.util.ResourceBundle;
import java.util.stream.Stream;
import org.springframework.context.i18n.LocaleContextHolder;

/** The Workbench operations whose definitions and lifecycle belong to Workflow. */
public final class WorkflowPanelOperations {
    static final String TYPE = "platform:Workflow";
    static final String SAVE_PATH = "/workflow/panel/save";
    static final String IMPACT_PATH = "/workflow/panel/{verb:activate|deactivate|delete}/inspect";
    static final String NOT_FOUND = "WORKFLOW_NOT_FOUND";
    private static final String COPY = "panels.workflow.";
    private static final String CONFIRMATION = "panels.confirmation.";
    private static final String BUNDLE = "workflow_panel";
    private static final String READ_FAILURE = "WORKFLOW_READ_FAILED";
    private static final String DIALECT = "http://json-schema.org/draft-07/schema#";
    private static final JSONObject EMPTY = of("type", "object", "properties", of(), "additionalProperties", false, "$schema", DIALECT);
    private static final JSONObject SAVED_ID = of("type", "object",
            "properties", of("id", of("type", "string", "minLength", 1)),
            "required", List.of("id"), "additionalProperties", true, "$schema", DIALECT);
    private static final JSONObject DRAFT = of("source", "draft");
    private static final JSONObject SELECTED = of("source", "input", "input", "workflow");
    private static final JSONObject TARGET = of("from", "target");
    private static final JSONObject SAVED = of("from", "data.id", "objectType", TYPE);

    enum Lifecycle {
        ACTIVATE("activate", "activated", WorkflowPanelRecords.ACTIVATE),
        DEACTIVATE("deactivate", "deactivated", WorkflowPanelRecords.DEACTIVATE),
        DELETE("delete", "deleted", WorkflowPanelRecords.DELETE);

        final String verb;
        final String done;
        final String id;

        Lifecycle(String verb, String done, String id) {
            this.verb = verb;
            this.done = done;
            this.id = id;
        }

        String impactKey() {
            return CONFIRMATION + verb + "WorkflowImpact";
        }
    }

    private WorkflowPanelOperations() {}

    public static List<Declaration> declarations() {
        var copy = new LabelSource(BUNDLE, COPY);
        var confirmation = new LabelSource(BUNDLE, CONFIRMATION);
        return Stream.concat(Stream.of(save()), Stream.of(Lifecycle.values()).map(WorkflowPanelOperations::lifecycle))
                .map(operation -> new Declaration(operation, copy, confirmation)).toList();
    }

    private static JSONObject save() {
        return operation(TYPE + ".save", "save", "form.save", DRAFT, List.of(),
                PanelOperationSchemas.formSaveInput(), SAVED_ID)
                .fluentPut("create", true)
                .fluentPut("requiredManagement", io.ontomato.dataengine.service.authorization.ObjectSave.WORKFLOW)
                .fluentPut("formErrorKeys", of("draft", COPY + "draftIdPresent", "existing", COPY + "targetIdMismatch"))
                .fluentPut("request", of("path", SAVE_PATH, "response", "ownerReceipt"))
                .fluentPut("result", savedResult());
    }

    private static JSONObject lifecycle(Lifecycle action) {
        boolean deleting = action == Lifecycle.DELETE;
        var result = deleting
                ? of("fields", List.of(), "objects", List.of(TARGET), "objectTypes", List.of(TYPE), "removed", List.of(TARGET))
                : savedResult();
        return operation(action.id, action.verb, "action", SELECTED,
                deleting ? List.of() : WorkflowController.CHANGE, EMPTY, deleting ? EMPTY : SAVED_ID)
                .fluentPut("record", request("/workflow/query", READ_FAILURE, "targetReadFailed")
                        .fluentPut("labelField", "name"))
                .fluentPut("request", request("/workflow/" + action.verb, "WORKFLOW_" + action.name() + "_FAILED",
                        deleting ? "deleteFailed" : "writeFailed").fluentPut("targetField", "id"))
                .fluentPut("availability", of("read", "lifecycleState"))
                .fluentPut("impact", request("/workflow/panel/" + action.verb + "/inspect", READ_FAILURE, "targetReadFailed")
                        .fluentPut("fromOwner", true).fluentPut("failureStatus", 404).fluentPut("ownerRefusalCode", true))
                .fluentPut("doneKey", COPY + action.done)
                .fluentPut("result", result);
    }

    private static JSONObject operation(String id, String verb, String kind, JSONObject target, Object permission,
                                        JSONObject inputSchema, JSONObject resultSchema) {
        return of("id", id, "objectType", TYPE, "labelKey", COPY + "operations." + verb,
                "kind", kind, "effect", "write", "batch", false, "target", target, "requiredManagement", permission,
                "inputSchema", inputSchema, "resultSchema", resultSchema);
    }

    private static JSONObject request(String path, String code, String failure) {
        return of("path", path, "failureCode", code, "failureKey", COPY + failure);
    }

    private static JSONObject savedResult() {
        return of("fields", List.of("id"), "objects", List.of(SAVED), "objectTypes", List.of(TYPE));
    }

    static JSONObject impact(Lifecycle action, List<Workflow> workflows, Integer count, Locale locale) {
        var copy = copy(locale);
        String summary = copy.getString(action.impactKey()).replace("{name}", workflows.getFirst().getName());
        if (count == null || count > 0) {
            String notice = count == null ? copy.getString(CONFIRMATION + "workflowTerminateRunsUnknown")
                    : copy.getString(CONFIRMATION + (count == 1 ? "workflowTerminateRunsOne" : "workflowTerminateRunsOther"))
                            .replace("{count}", count.toString());
            summary = copy.getString(CONFIRMATION + "workflowImpactWithTermination")
                    .replace("{notice}", notice).replace("{base}", summary);
        }
        var objects = workflows.stream().map(workflow ->
                of("target", of("objectType", TYPE, "primaryKey", workflow.getId()), "label", workflow.getName())).toList();
        return of("summary", summary, "objects", objects, "total", objects.size());
    }

    static JSONObject saveReceipt(JSONObject reply, Locale locale) {
        if (reply.getBooleanValue("success")) {
            return of("kind", "success", "data", reply.get("data"));
        }
        String code = reply.getString("code");
        String message = reply.getString("message");
        if (message == null || message.isBlank()) message = text(locale, "writeFailed");
        boolean hasCode = code != null && !code.isBlank();
        var receipt = of("kind", hasCode ? "refusal" : "failure",
                "code", hasCode ? code : "WORKFLOW_SAVE_FAILED",
                "message", message);
        if (reply.get("errors") != null) receipt.put("errors", reply.get("errors"));
        return receipt;
    }

    static String text(Locale locale, String key) {
        return copy(locale).getString(COPY + key);
    }

    static String formError(String reason, String path) {
        return copy(LocaleContextHolder.getLocale()).getString(COPY + "formError." + reason).replace("{path}", path);
    }

    private static ResourceBundle copy(Locale locale) {
        if ("zh".equals(locale.getLanguage())) {
            var script = locale.getScript();
            var region = locale.getCountry();
            locale = "Hant".equals(script) || List.of("TW", "HK", "MO").contains(region)
                    ? Locale.TAIWAN : Locale.SIMPLIFIED_CHINESE;
        }
        return ResourceBundle.getBundle(BUNDLE, locale,
                ResourceBundle.Control.getNoFallbackControl(ResourceBundle.Control.FORMAT_PROPERTIES));
    }
}
