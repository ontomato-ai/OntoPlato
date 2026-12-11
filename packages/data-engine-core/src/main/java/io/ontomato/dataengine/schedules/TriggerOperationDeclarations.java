package io.ontomato.dataengine.schedules;

import static com.alibaba.fastjson2.JSONObject.of;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb.*;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.trigger.Trigger;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.Declaration;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.LabelSource;
import io.ontomato.dataengine.paneloperations.PanelOperationSchemas;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import java.util.List;

public final class TriggerOperationDeclarations {
  private static final String TYPE = TriggerPanelOperations.TYPE;
  private static final String COPY = "platformSchedules.panelManagement.";
  private static final String DIALECT = "http://json-schema.org/draft-07/schema#";
  private static final List<LabelSource> LABELS = List.of(
      new LabelSource(PanelOperationCatalog.SCHEDULE_RUN_LANG_BUNDLE, COPY),
      new LabelSource(PanelOperationCatalog.SCHEDULE_RUN_LANG_BUNDLE, "platformSchedules.action.runNow"));
  private static final JSONObject NON_EMPTY_STRING = of("type", "string", "minLength", 1);
  private static final JSONObject REVISION = of("type", "integer", "minimum", 1, "maximum", 9007199254740991L);
  private static final JSONObject EMPTY = schema(of(), List.of(), false);
  private static final JSONObject CREATE_INPUT = PanelOperationSchemas.formSaveInput();
  private static final JSONObject SAVE_INPUT = saveInput();
  private static final JSONObject ENABLED_INPUT = schema(
      of("enabled", of("type", "boolean"), "revision", REVISION), List.of("enabled", "revision"), false);
  private static final JSONObject STATUS_INPUT = schema(
      of("status", of("type", "string", "enum", List.of(Trigger.PENDING_REVIEW, Trigger.PUBLISHED, Trigger.UNUSED)),
          "revision", REVISION, "enabled", of("type", "boolean")),
      List.of("status", "revision"), false);
  private static final JSONObject REVISION_INPUT = schema(of("revision", REVISION), List.of("revision"), false);
  private static final JSONObject TASK_RESULT = schema(of("id", NON_EMPTY_STRING), List.of("id"), true);
  private static final JSONObject RUN_RESULT = schema(
      of("id", NON_EMPTY_STRING, "taskId", NON_EMPTY_STRING, "status", NON_EMPTY_STRING),
      List.of("id", "taskId", "status"), true);
  private static final JSONObject ID_RESULT = schema(of("id", NON_EMPTY_STRING), List.of("id"), false);

  private TriggerOperationDeclarations() {}

  public static List<Declaration> declarations() {
    return List.of(
        form(TYPE + ".save", "save", EDIT, SAVE_INPUT, TASK_RESULT),
        form("triggers.create", "create", EDIT, CREATE_INPUT, TASK_RESULT)
            .fluentPut("create", true)
            .fluentPut("formTarget", "draft"),
        action("triggers.runNow", "run-now", "platformSchedules.action.runNow", USE, EMPTY, RUN_RESULT, "data.taskId"),
        action("triggers.setEnabled", "enabled", COPY + "setEnabled", EDIT, ENABLED_INPUT, TASK_RESULT, "data.id"),
        action("triggers.setStatus", "status", COPY + "setStatus", EDIT, STATUS_INPUT, TASK_RESULT, "data.id"),
        action("triggers.delete", "delete", COPY + "delete", EDIT, REVISION_INPUT, ID_RESULT, "target")
            .fluentPut("impact", of("summaryKey", COPY + "deleteImpact"))
            .fluentPut("doneKey", COPY + "deleted")
            .fluentPut("result", of("objectTypes", List.of(TYPE), "objects", List.of(of("from", "target")),
                "removed", List.of(of("from", "target"))))
    ).stream().map(operation -> new Declaration(operation, LABELS)).toList();
  }

  private static JSONObject saveInput() {
    var input = PanelOperationSchemas.formSaveInput();
    input.getJSONObject("properties").put("revision", REVISION);
    input.put("required", List.of("values", "revision"));
    return input;
  }

  private static JSONObject schema(JSONObject properties, List<String> required, boolean extra) {
    var object = of("type", "object", "properties", properties, "additionalProperties", extra, "$schema", DIALECT);
    if (!required.isEmpty()) object.put("required", required);
    return object;
  }

  private static JSONObject form(String id, String path, Verb permission, JSONObject input, JSONObject result) {
    return base(id, path, COPY + path, "form.save", of("source", "draft"), permission, input, result, "data.id");
  }

  private static JSONObject action(String id, String path, String label, Verb permission, JSONObject input,
      JSONObject result, String changed) {
    return base(id, path, label, "action", of("source", "input", "input", "task"), permission, input, result, changed)
        .fluentPut("record", of("path", TriggerPanelOperations.RECORD_PATH, "labelField", "title",
            "httpErrors", "ownerCode", "authErrors", "preserve"));
  }

  private static JSONObject base(String id, String path, String label, String kind, JSONObject target,
      Verb permission, JSONObject input, JSONObject result, String changed) {
    return of("id", id, "objectType", TYPE, "kind", kind, "effect", "write", "batch", false,
        "target", target, "labelKey", label,
        "requiredManagement", ("triggers.create".equals(id) || "platform:Trigger.save".equals(id)) ? "trigger.save" : List.of(),
        "inputSchema", input, "resultSchema", result,
        "request", of("path", TriggerPanelOperations.ROUTE + "/" + path, "body", "call", "response", "ownerReceipt"),
        "result", of("objectTypes", List.of(TYPE), "objects", List.of(of("from", changed, "objectType", TYPE))));
  }
}
