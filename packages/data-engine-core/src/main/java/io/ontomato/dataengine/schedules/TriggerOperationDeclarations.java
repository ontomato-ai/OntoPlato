package io.ontomato.dataengine.schedules;

import static com.alibaba.fastjson2.JSONObject.of;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb.*;

import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.JsonNode;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.Declaration;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.LabelSource;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import java.util.List;

public final class TriggerOperationDeclarations {
  static final JsonNode SCHEMAS = TriggerPanelCopy.json("/ontology-contracts/trigger-operation-schemas.json");
  private static final String TYPE = TriggerPanelOperations.TYPE;
  private static final String COPY = "platformSchedules.panelManagement.";
  private static final LabelSource LABELS = new LabelSource(TriggerPanelCopy::labels);
  private static final String RECORD_PATH = "/platform/triggers/{id}";

  private TriggerOperationDeclarations() {}

  public static List<Declaration> declarations() {
    return List.of(
        form(TYPE + ".save", "save", EDIT, SCHEMAS.get("save"), SCHEMAS.get("task"))
            .fluentPut("formDraftCheck", partialDraftCheck()),
        form("triggers.create", "create", CREATE, SCHEMAS.get("create"), SCHEMAS.get("task"))
            .fluentPut("create", true)
            .fluentPut("formTarget", "draft"),
        operation("triggers.runNow", "run-now", "platformSchedules.action.runNow", USE, SCHEMAS.get("empty"),
            SCHEMAS.get("run"), "data.taskId"),
        operation("triggers.setEnabled", "enabled", COPY + "setEnabled", EDIT, SCHEMAS.get("enabled"),
            SCHEMAS.get("task"), "data.id"),
        operation("triggers.setStatus", "status", COPY + "setStatus", EDIT, SCHEMAS.get("status"),
            SCHEMAS.get("task"), "data.id"),
        operation("triggers.delete", "delete", COPY + "delete", EDIT, SCHEMAS.get("revision"), SCHEMAS.get("id"), "target")
            .fluentPut("impact", of("summaryKey", COPY + "deleteImpact"))
            .fluentPut("doneKey", COPY + "deleted")
            .fluentPut("result", of("objectTypes", List.of(TYPE), "objects", List.of(of("from", "target")),
                "removed", List.of(of("from", "target"))))
    ).stream().map(operation -> new Declaration(operation, LABELS)).toList();
  }

  /** A partial submission projects only objects it must traverse. Selected fields remain opaque until the write. */
  private static JSONObject partialDraftCheck() {
    return of("type", "object",
        "if", of("required", List.of("submittedFields"), "properties", of("submittedFields", excludes("/task"))),
        "then", of("properties", of("values", objectShape("task", of("type", "object"))),
            "if", of("properties", of("submittedFields", excludes("/task/capabilityContent"))),
            "then", of("properties", of("values", objectShape("task",
                objectShape("capabilityContent", of("type", "object")))))));
  }

  private static JSONObject excludes(String pointer) {
    return of("type", "array", "not", of("type", "array", "contains", of("const", pointer)));
  }

  private static JSONObject objectShape(String field, JSONObject schema) {
    return of("type", "object", "properties", of(field, schema));
  }

  private static JSONObject form(String id, String path, Verb permission, Object input, Object result) {
    return operation(id, path, COPY + path, permission, input, result, "data.id")
        .fluentPut("kind", "form.save").fluentPut("target", of("source", "draft"));
  }

  private static JSONObject operation(String id, String path, String label, Verb permission, Object input,
      Object result, String changed) {
    var request = of("path", TriggerPanelOperations.ROUTE + "/" + path, "body", "call", "response", "ownerReceipt");
    if ("create".equals(path) || "run-now".equals(path)) request.put("intentHeader", "Idempotency-Key");
    return of("id", id, "objectType", TYPE, "kind", "action", "effect", "write", "batch", false,
        "target", of("source", "input", "input", "task"), "labelKey", label,
        "permission", permission == CREATE ? "TRIGGER:CREATE" : List.of("TRIGGER:VIEW", "TRIGGER:" + permission), "inputSchema", input, "resultSchema", result,
        "request", request, "record", of("path", RECORD_PATH, "method", "GET", "labelField", "title", "errorSchema", SCHEMAS.get("recordError")),
        "result", of("objectTypes", List.of(TYPE), "objects", List.of(of("from", changed, "objectType", TYPE))));
  }
}
