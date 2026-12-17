package io.ontomato.dataengine.schedules;

import io.ontomato.dataengine.service.authorization.ObjectSave;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import static io.ontomato.dataengine.schedules.ScheduleJson.*;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import jakarta.servlet.http.HttpServletRequest;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import java.util.Locale;
import java.util.UUID;
import lombok.RequiredArgsConstructor;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

@RestController
@Owned
@RequestMapping("/platform/triggers")
@RequiredArgsConstructor
public class PlatformTaskController {
  private final PlatformTasks service;
  private final LangService language;

  @ExceptionHandler({io.ontomato.dataengine.service.agent.AgentHttpException.class,
      org.springframework.web.server.ResponseStatusException.class, IllegalArgumentException.class,
      org.springframework.http.converter.HttpMessageNotReadableException.class,
      org.springframework.beans.TypeMismatchException.class,
      org.springframework.web.bind.ServletRequestBindingException.class})
  public ResponseEntity<?> failure(Exception error, Locale locale, HttpServletRequest request) {
    var pattern = request.getAttribute(org.springframework.web.servlet.HandlerMapping.BEST_MATCHING_PATTERN_ATTRIBUTE);
    if (!TriggerPanelOperations.MAPPING.equals(pattern)) return scheduleFailure(error, locale);
    var variables = (java.util.Map<?, ?>) request.getAttribute(
        org.springframework.web.servlet.HandlerMapping.URI_TEMPLATE_VARIABLES_ATTRIBUTE);
    return TriggerPanelOperations.receipt(error, language, locale, "save".equals(variables.get("operation")));
  }

  private ResponseEntity<ObjectNode> scheduleFailure(Exception error, Locale locale) {
    int status =
        error instanceof io.ontomato.dataengine.service.agent.AgentHttpException credential
            ? credential.status()
            : error instanceof org.springframework.web.ErrorResponse problem
            ? problem.getStatusCode().value()
            : error instanceof IllegalArgumentException
                    || error
                        instanceof
                        org.springframework.http.converter.HttpMessageNotReadableException
                    || error instanceof org.springframework.beans.TypeMismatchException
                    || error instanceof org.springframework.web.bind.ServletRequestBindingException
                ? 400
                : 503;
    if (status >= 500) status = 503;
    String code =
        error instanceof io.ontomato.dataengine.service.agent.AgentHttpException credential
            ? credential.code()
            : error instanceof ScheduleException schedule
            ? schedule.code
            : status == 401
                ? "UNAUTHENTICATED"
                : status == 403
                    ? "PERMISSION_DENIED"
                    : status == 404
                        ? "TASK_NOT_FOUND"
                        : status == 400 ? "INVALID_REQUEST" : "DEPENDENCY_UNAVAILABLE";
    String message =
        error instanceof io.ontomato.dataengine.service.agent.AgentHttpException credential
            ? credential.getMessage()
            : error instanceof org.springframework.web.server.ResponseStatusException http
            ? http.getReason()
            : status >= 500 ? "Task service unavailable" : "Invalid request";
    var detail =
        ScheduleJson.object(
            "code", code, "message", message == null ? "Task request refused" : message);
    if (error instanceof ScheduleException schedule)
      schedule.details.forEach(
          (key, value) -> detail.set(key, value instanceof TaskDefinition.FrequencyBound bound
              ? ScheduleJson.array().add(bound.localized(language, locale.toLanguageTag()))
              : value instanceof PlatformTasks.LocalizedMessage text
              ? ScheduleJson.JSON.valueToTree(text.in(language, locale.toLanguageTag()))
              : ScheduleJson.JSON.valueToTree(value)));
    return ResponseEntity.status(status)
        .body(
            ScheduleJson.object(
                "error",
                detail,
                "correlationId",
                java.util.Objects.toString(
                    org.apache.logging.log4j.ThreadContext.get("correlationId"), "schedule")));
  }

  record PanelTriggerId(String id) {}

  @PostMapping(TriggerPanelOperations.RECORD_SUBPATH)
  public ObjectNode panelRecord(@RequestBody PanelTriggerId input) {
    if (input == null || input.id() == null || input.id().isEmpty()) {
      throw ScheduleJson.bad("Missing trigger identifier");
    }
    var task = service.detail(input.id());
    return object("success", true, "data", object("title", task.get("title")));
  }

  @ManagementEndpoint(value = {ObjectSave.TRIGGER, PlatformTasks.CHANGE}, enforced = false)
  @PostMapping(TriggerPanelOperations.WRITE_PATH)
  public ResponseEntity<ObjectNode> panelWrite(@PathVariable String operation, @RequestBody JsonNode call,
      @RequestHeader(value = "Idempotency-Key", required = false) UUID intentId, Locale locale,
      HttpServletRequest request) {
    return TriggerPanelOperations.execute(service, language, operation, call, intentId, locale, PreviewExecution.isPreview(request));
  }

  @GetMapping
  public JsonNode list(
      @RequestParam(required = false) String appId,
      @RequestParam(required = false) String targetKind,
      @RequestParam(required = false) String status,
      @RequestParam(defaultValue = "false") boolean countOnly,
      jakarta.servlet.http.HttpServletRequest request) {
    if (request.getParameterMap().keySet().stream()
        .anyMatch(key -> !java.util.Set.of("appId", "targetKind", "status", "countOnly").contains(key)))
      throw ScheduleJson.bad("Unknown list filter");
    return service.list(appId, targetKind, status, countOnly);
  }

  @GetMapping("/targets")
  public JsonNode targets() {
    return service.targets();
  }

  @PostMapping("/applications/{appId}/form")
  public JsonNode form(@PathVariable String appId, @RequestBody JsonNode input, Locale locale) {
    return service.form(appId, input, locale.toLanguageTag());
  }

  @ManagementEndpoint(value = {ObjectSave.TRIGGER, PlatformTasks.CHANGE}, enforced = false)
  @PostMapping
  public ResponseEntity<JsonNode> create(
      @RequestHeader("Idempotency-Key") UUID id,
      @RequestBody JsonNode input,
      @RequestParam(defaultValue = "true") boolean enabled,
      Locale locale) {
    var result = service.create(id, input, locale.toLanguageTag(), enabled);
    return ResponseEntity.status(result.created() ? 201 : 200).body(result.task());
  }

  @GetMapping("/{id}")
  public JsonNode task(@PathVariable String id) {
    return service.detail(id);
  }

  @GetMapping("/{id}/runs/{runId}")
  public JsonNode getRun(@PathVariable String id, @PathVariable UUID runId) {
    return service.detail(id, runId);
  }

  @ManagementEndpoint(value = {ObjectSave.TRIGGER, PlatformTasks.CHANGE}, enforced = false)
  @PutMapping("/{id}")
  public JsonNode update(@PathVariable String id, @RequestBody JsonNode input, Locale locale) {
    return service.update(id, input, locale.toLanguageTag());
  }

  @ManagementEndpoint(value = PlatformTasks.CHANGE, enforced = false)
  @PutMapping("/{id}/enabled")
  public JsonNode enabled(@PathVariable String id, @RequestBody JsonNode input, Locale locale) {
    return service.enabled(id, input, locale.toLanguageTag());
  }

  @ManagementEndpoint(value = PlatformTasks.CHANGE, enforced = false)
  @PutMapping("/{id}/status")
  public JsonNode status(@PathVariable String id, @RequestBody JsonNode input, Locale locale) {
    return service.status(id, input, locale.toLanguageTag());
  }

  @DeleteMapping("/{id}")
  public ResponseEntity<Void> delete(
      @PathVariable String id, @RequestHeader("If-Match") String revision) {
    service.delete(id, revision);
    return ResponseEntity.noContent().build();
  }

  @PostMapping("/{id}/runs")
  public ResponseEntity<JsonNode> run(
      @PathVariable String id, @RequestHeader("Idempotency-Key") UUID key, Locale locale,
      jakarta.servlet.http.HttpServletRequest request) {
    return ResponseEntity.accepted().body(service.manual(id, key, locale.toLanguageTag(), PreviewExecution.isPreview(request)));
  }

  /** The HTTP ingress path; the sign-in check lets it through so each trigger decides who may send events. */
  public static final String EVENTS_PATH = "/platform/triggers/*/events";

  /** Event-driven triggers accept one idempotent event per call. */
  @PostMapping(value = "/{id}/events", consumes = {"application/json", "application/*+json"})
  public ResponseEntity<JsonNode> event(
      @PathVariable String id,
      @RequestHeader(value = "Idempotency-Key", required = false) UUID key,
      Locale locale,
      jakarta.servlet.http.HttpServletRequest request) throws java.io.IOException {
    return ResponseEntity.accepted().body(
        service.event(id, request.getInputStream(), key, locale.toLanguageTag(), PreviewExecution.isPreview(request)));
  }

  @PostMapping("/{id}/runs/{runId}/cancel")
  public JsonNode cancel(
      @PathVariable String id,
      @PathVariable UUID runId,
      @RequestBody(required = false) JsonNode input,
      Locale locale) {
    return service.cancel(id, runId, input == null ? ScheduleJson.object() : input,
        locale.toLanguageTag());
  }

  @PostMapping("/{id}/runs/{runId}/retry")
  public ResponseEntity<JsonNode> retry(
      @PathVariable String id,
      @PathVariable UUID runId,
      @RequestHeader("Idempotency-Key") UUID retryId,
      Locale locale) {
    return ResponseEntity.accepted().body(
        service.retry(id, runId, retryId, locale.toLanguageTag()));
  }

  @GetMapping("/{id}/runs")
  public JsonNode history(
      @PathVariable String id,
      @RequestParam(required = false) String cursor,
      @RequestParam(defaultValue = "20") int limit) {
    return service.history(id, cursor, limit);
  }
}
