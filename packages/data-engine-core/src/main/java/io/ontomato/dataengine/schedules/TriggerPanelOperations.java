package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.*;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.fasterxml.jackson.databind.node.TextNode;
import java.util.Locale;
import java.util.UUID;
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
    keys(call, "target", "input");
    var target = call.get("target");
    var input = call.get("input");
    if (input == null || !input.isObject()) throw bad("Expected operation input");
    String tag = locale.toLanguageTag();
    var messages = TriggerPanelCopy.messages(TriggerPanelCopy.locale(locale));
    if ("create".equals(operation)) {
      keys(target, "kind", "id");
      if (!"draft".equals(target.path("kind").asText())) throw bad("Expected a draft trigger");
      keys(input, "values", "submittedFields");
      var submission = TriggerPanelSubmission.prepare(tasks, object(), input, tag, messages::get);
      var result = tasks.create(requireIntent(intentId), submission.body(), tag, submission.enabled());
      return ResponseEntity.status(result.created() ? 201 : 200).body(object("kind", "success", "data", result.task()));
    }
    keys(target, "kind", "objectType", "primaryKey");
    if (!"object".equals(target.path("kind").asText()) || !TYPE.equals(target.path("objectType").asText()))
      throw bad("Expected a trigger target");
    if (!target.path("primaryKey").isTextual() || target.get("primaryKey").textValue().isEmpty())
      throw bad("Missing primaryKey");
    var id = target.get("primaryKey").textValue();
    return switch (operation) {
      case "save" -> {
        keys(input, "values", "revision", "submittedFields");
        var task = tasks.detail(id);
        PlatformTasks.revision(input);
        var submission = TriggerPanelSubmission.prepare(tasks, task, input, tag, messages::get);
        yield ResponseEntity.ok(object("kind", "success", "data", tasks.update(id, submission.body(), tag)));
      }
      case "run-now" -> {
        keys(input);
        var run = tasks.manual(id, requireIntent(intentId), tag, preview);
        var status = run.get("status").textValue();
        var key = switch (status) {
          case "running" -> COPY + "runStarted";
          case "completed" -> "platformSchedules.runStatus."
              + ("workflow".equals(run.at("/snapshot/targetKind").textValue()) ? "workflowStarted" : status);
          default -> "platformSchedules.runStatus." + status;
        };
        yield ResponseEntity.accepted().body(object("kind", "success", "data", run,
            "message", messages.getOrDefault(key, key)));
      }
      case "enabled" -> {
        var task = tasks.enabled(id, input, tag);
        var message = messages.get(COPY + (input.get("enabled").booleanValue() ? "enabled" : "disabled"));
        yield ResponseEntity.ok(object("kind", "success", "data", task, "message", message));
      }
      case "status" -> ResponseEntity.ok(object("kind", "success", "data", tasks.status(id, input, tag)));
      case "delete" -> {
        keys(input, "revision");
        tasks.delete(id, "\"" + PlatformTasks.revision(input) + "\"");
        yield ResponseEntity.ok(object("kind", "success", "data", object("id", id)));
      }
      default -> throw bad("Unknown trigger panel operation");
    };
  }

  private static UUID requireIntent(UUID intentId) {
    if (intentId == null) throw bad("Missing Idempotency-Key");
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
