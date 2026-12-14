package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.*;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;
import java.util.function.Function;
import org.springframework.beans.TypeMismatchException;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.ErrorResponse;
import org.springframework.web.bind.ServletRequestBindingException;
import org.springframework.web.server.ResponseStatusException;

final class TriggerPanelOperations {
  static final String TYPE = "platform:Trigger";
  static final String PATH = "/panel-operation";
  static final String ROUTE = "/platform/triggers" + PATH;
  static final String RECORD_SUBPATH = PATH + "/record";
  static final String RECORD_PATH = "/platform/triggers" + RECORD_SUBPATH;
  static final String WRITE_PATH = PATH + "/{operation:create|save|run-now|enabled|status|delete}";
  static final String MAPPING = "/platform/triggers" + WRITE_PATH;
  private static final String COPY = "platformSchedules.panelManagement.";

  private TriggerPanelOperations() {}

  static ResponseEntity<ObjectNode> execute(PlatformTasks tasks, LangService language, String operation, JsonNode call,
      UUID intentId, Locale locale, boolean preview) {
    String tag = locale.toLanguageTag();
    Function<String, String> text = key -> language.get(tag, key);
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
        PlatformTasks.revision(input, text.apply("platformSchedules.panelInput.revision"));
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
        yield ResponseEntity.accepted().body(object("kind", "success", "data", run, "message", text.apply(key)));
      }
      case "enabled" -> {
        var task = tasks.enabled(id, input, tag);
        var message = text.apply(COPY + (input.get("enabled").booleanValue() ? "enabled" : "disabled"));
        yield ResponseEntity.ok(object("kind", "success", "data", task, "message", message));
      }
      case "status" -> ResponseEntity.ok(object("kind", "success", "data", tasks.status(id, input, tag)));
      case "delete" -> {
        panelKeys(input, text, "revision");
        tasks.delete(id, "\"" + PlatformTasks.revision(input, text.apply("platformSchedules.panelInput.revision")) + "\"");
        yield ResponseEntity.ok(object("kind", "success", "data", object("id", id)));
      }
      default -> throw new IllegalStateException("Unknown trigger panel operation: " + operation);
    };
  }

  static ResponseEntity<ObjectNode> receipt(Exception error, LangService language, Locale locale, boolean save) {
    String tag = locale.toLanguageTag();
    if (error instanceof HttpMessageNotReadableException || error instanceof TypeMismatchException) {
      return ResponseEntity.badRequest().body(object("kind", "refusal", "code", "INVALID_REQUEST",
          "message", language.get(tag, "platformSchedules.panelInput.request")));
    }
    int status = error instanceof AgentHttpException credential ? credential.status()
        : error instanceof ErrorResponse problem ? problem.getStatusCode().value()
        : error instanceof IllegalArgumentException || error instanceof ServletRequestBindingException ? 400 : 503;
    if (status >= 500) status = 503;
    String code = error instanceof AgentHttpException credential ? credential.code()
        : error instanceof ScheduleException schedule ? schedule.code
        : status == 401 ? "UNAUTHENTICATED" : status == 403 ? "PERMISSION_DENIED"
        : status == 404 ? "TASK_NOT_FOUND" : status == 400 ? "INVALID_REQUEST" : "DEPENDENCY_UNAVAILABLE";
    String message = error instanceof AgentHttpException credential ? credential.getMessage()
        : error instanceof ResponseStatusException http ? http.getReason()
        : status >= 500 ? "Task service unavailable" : "Invalid request";
    if (message == null || message.isEmpty()) message = "Task request refused";
    if (error instanceof ScheduleException schedule) {
      if (save && ("REVISION_CONFLICT".equals(code) || "FORM_CHANGED".equals(code))) {
        var key = "REVISION_CONFLICT".equals(code) ? "platformSchedules.panelErrors.revisionConflict" : "platformSchedules.form.formChanged";
        return ResponseEntity.status(status).body(object("kind", "refusal", "code", code, "message", language.get(tag, key)));
      }
      if (schedule.details.get("fields") instanceof ArrayNode fields) {
        var errors = array();
        for (var field : fields) {
          var copy = ((ObjectNode) field).deepCopy();
          copy.put("field", field.get("field").textValue().replaceFirst("^/content(?:/activation/values)?/", "/"));
          errors.add(copy);
        }
        return ResponseEntity.status(status).body(object("kind", "refusal", "code", code, "message", message, "errors", errors));
      }
    }
    return ResponseEntity.status(status).body(object("kind", status >= 500 ? "failure" : "refusal",
        "code", code, "message", message));
  }

  private static ScheduleException invalidInput(Function<String, String> text, String key) {
    return bad(text.apply("platformSchedules.panelInput." + key));
  }

  private static void panelKeys(JsonNode object, Function<String, String> text, String... allowed) {
    if (object == null || !object.isObject()) throw invalidInput(text, "object");
    var expected = Set.of(allowed);
    object.fieldNames().forEachRemaining(field -> {
      if (!expected.contains(field)) throw bad(text.apply("platformSchedules.panelInput.field").replace("{field}", field));
    });
  }

  private static UUID requireIntent(UUID intentId, Function<String, String> text) {
    if (intentId == null) throw invalidInput(text, "intent");
    return intentId;
  }
}
