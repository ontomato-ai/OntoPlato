package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.*;
import static io.ontomato.dataengine.schedules.TriggerPanelCopy.inputText;
import static io.ontomato.dataengine.schedules.TriggerPanelCopy.invalidInput;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.fasterxml.jackson.databind.node.TextNode;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;
import java.util.function.Function;
import java.util.stream.StreamSupport;
import org.springframework.http.ResponseEntity;

final class TriggerPanelOperations {
  static final String TYPE = "platform:Trigger";
  static final String PATH = "/panel-operation";
  static final String ROUTE = "/platform/triggers" + PATH;
  static final String WRITE_PATH = PATH + "/{operation:create|save|run-now|enabled|status|delete}";
  static final String MAPPING = "/platform/triggers" + WRITE_PATH;
  private static final String COPY = "platformSchedules.panelManagement.";

  private TriggerPanelOperations() {}

  static ResponseEntity<ObjectNode> execute(PlatformTasks tasks, String operation, JsonNode call,
      UUID intentId, Locale locale, boolean preview) {
    String tag = locale.toLanguageTag();
    var messages = TriggerPanelCopy.messages(TriggerPanelCopy.locale(locale));
    Function<String, String> text = messages::get;
    panelKeys(call, text, "target", "input");
    var target = call.get("target");
    var input = call.path("input");
    if (!input.isObject()) throw invalidInput(text, "input");
    if ("create".equals(operation)) {
      panelKeys(target, text, "kind", "id");
      if (!"draft".equals(target.path("kind").asText())) throw invalidInput(text, "draft");
      panelKeys(input, text, "values", "submittedFields");
      var submission = TriggerPanelSubmission.prepare(tasks, object(), input, tag, text);
      var result = tasks.create(requireIntent(intentId, text), submission.body(), tag, submission.enabled());
      return ResponseEntity.status(result.created() ? 201 : 200).body(object("kind", "success", "data", result.task()));
    }
    panelKeys(target, text, "kind", "objectType", "primaryKey");
    if (!"object".equals(target.path("kind").asText()) || !TYPE.equals(target.path("objectType").asText()))
      throw invalidInput(text, "target");
    if (!target.path("primaryKey").isTextual() || target.get("primaryKey").textValue().isEmpty())
      throw invalidInput(text, "primaryKey");
    var id = target.get("primaryKey").textValue();
    return switch (operation) {
      case "save" -> {
        panelKeys(input, text, "values", "revision", "submittedFields");
        var task = tasks.detail(id);
        PlatformTasks.revision(input, inputText(text, "revision"));
        var submission = TriggerPanelSubmission.prepare(tasks, task, input, tag, text);
        yield ResponseEntity.ok(object("kind", "success", "data", tasks.update(id, submission.body(), tag)));
      }
      case "run-now" -> {
        panelKeys(input, text);
        var run = tasks.manual(id, requireIntent(intentId, text), tag, preview);
        var status = run.get("status").textValue();
        var key = switch (status) {
          case "running" -> COPY + "runStarted";
          case "completed" -> "platformSchedules.runStatus."
              + ("workflow".equals(run.at("/snapshot/targetKind").textValue()) ? "workflowStarted" : status);
          default -> "platformSchedules.runStatus." + status;
        };
        yield ResponseEntity.accepted().body(object("kind", "success", "data", run,
            "message", messages.get(key)));
      }
      case "enabled" -> {
        var task = tasks.enabled(id, input, tag);
        var message = messages.get(COPY + (input.get("enabled").booleanValue() ? "enabled" : "disabled"));
        yield ResponseEntity.ok(object("kind", "success", "data", task, "message", message));
      }
      case "status" -> ResponseEntity.ok(object("kind", "success", "data", tasks.status(id, input, tag)));
      case "delete" -> {
        panelKeys(input, text, "revision");
        tasks.delete(id, "\"" + PlatformTasks.revision(input, inputText(text, "revision")) + "\"");
        yield ResponseEntity.ok(object("kind", "success", "data", object("id", id)));
      }
      default -> throw new IllegalStateException("Unknown trigger panel operation: " + operation);
    };
  }

  private static void panelKeys(JsonNode object, Function<String, String> text, String... allowed) {
    if (object == null || !object.isObject()) throw invalidInput(text, "object");
    var expected = Set.of(allowed);
    object.fieldNames().forEachRemaining(field -> {
      if (!expected.contains(field)) throw bad(inputText(text, "field").replace("{field}", field));
    });
  }

  private static UUID requireIntent(UUID intentId, Function<String, String> text) {
    if (intentId == null) throw invalidInput(text, "intent");
    return intentId;
  }

  static ResponseEntity<ObjectNode> failure(ResponseEntity<ObjectNode> response, Locale locale, boolean save) {
    var detail = (ObjectNode) response.getBody().get("error");
    var status = response.getStatusCode().value();
    var code = detail.get("code").textValue();
    var message = detail.get("message").textValue();
    if (message.isEmpty() || detail.has("form") != "FORM_CHANGED".equals(code)
        || !StreamSupport.stream(TriggerOperationDeclarations.SCHEMAS.at("/httpErrorCode/enum").spliterator(), false)
            .anyMatch(TextNode.valueOf(code)::equals)) return response;
    var fields = detail.get("fields");
    if (fields != null || "FIELD_VALIDATION_FAILED".equals(code)) {
      var errors = array();
      boolean frequency = "INVALID_REQUEST".equals(code) && fields != null && !fields.isEmpty()
          && StreamSupport.stream(fields.spliterator(), false).allMatch(field ->
              "invalid_number".equals(field.path("code").asText()) && field.path("field").asText().startsWith("/frequency/"));
      if (frequency) {
        code = "FIELD_VALIDATION_FAILED";
        status = 422;
        message = fields.get(0).get("message").textValue();
      }
      if (fields != null) for (var field : fields) {
        var copy = ((ObjectNode) field).deepCopy();
        var path = field.get("field").textValue();
        copy.put("field", frequency ? "/task" + path : path.replaceFirst("^/content(?:/activation/values)?/", "/"));
        if (frequency) copy.put("code", "invalid_format");
        errors.add(copy);
      }
      return ResponseEntity.status(status).body(object("kind", "refusal", "code", code, "message", message, "errors", errors));
    }
    if (save && ("REVISION_CONFLICT".equals(code) || "FORM_CHANGED".equals(code))) {
      var key = "REVISION_CONFLICT".equals(code) ? "panelErrors.revisionConflict" : "form.formChanged";
      message = TriggerPanelCopy.messages(TriggerPanelCopy.locale(locale)).get("platformSchedules." + key);
      return ResponseEntity.status(status).body(object("kind", "refusal", "code", code, "message", message));
    }
    return ResponseEntity.status(status).body(object("kind", status >= 500 ? "failure" : "refusal",
        "code", code, "message", message, "details", detail));
  }
}
