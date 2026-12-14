package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.*;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.impl.LangServiceImpl;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class TriggerPanelOperationsTest {
  private static final String ID = "legacy:correct status";
  private static final UUID INTENT = UUID.fromString("00000000-0000-4000-8000-000000000014");
  private static final ObjectNode TARGET = object("kind", "object", "objectType", "platform:Trigger", "primaryKey", ID);
  private final PlatformTasks tasks = mock(PlatformTasks.class);
  private final LangService lang = mock(LangService.class);
  private final MockMvc http =
      MockMvcBuilders.standaloneSetup(new PlatformTaskController(tasks, lang)).build();

  @BeforeEach
  void setUpLang() {
    when(lang.get(anyString(), anyString())).thenAnswer(invocation -> {
      String locale = invocation.getArgument(0);
      String key = invocation.getArgument(1);
      var messages = LangServiceImpl.scheduleRunMessages(locale);
      if (messages.containsKey(key)) return messages.get(key);
      if ("platformSchedules.frequency.aboveMaximum".equals(key)) return "Must be at most {limit}.";
      if ("platformSchedules.frequency.belowMinimum".equals(key)) return "Must be at least {limit}.";
      return LangServiceImpl.scheduleRunMessages("en").getOrDefault(key, key);
    });
  }

  private MockHttpServletRequestBuilder panel(String action, JsonNode target,
      JsonNode input) {
    return post(TriggerPanelOperations.ROUTE + "/" + action)
        .contentType(MediaType.APPLICATION_JSON).content(object("target", target, "input", input).toString());
  }

  @Test
  void taskNamedPanelOperationStillUsesTheManualRunEndpoint() throws Exception {
    http.perform(post("/platform/triggers/panel-operation/runs").header("Idempotency-Key", INTENT))
        .andExpect(handler().methodName("run")).andExpect(status().isAccepted());
    verify(tasks).manual(eq("panel-operation"), eq(INTENT), anyString(), eq(false));
  }

  @Test
  void draftCreationUsesTheOperationIntentAndKeepsPendingReview() throws Exception {
    when(tasks.create(eq(INTENT), any(), eq("en"), eq(false))).thenAnswer(invocation -> {
      JsonNode body = invocation.getArgument(1);
      assertEquals(object("kind", "action", "id", "correct-status", "parameters", object("count", 3),
          "runStartParameters", array().add("requestedAt")), body.at("/content/activation"));
      return new PlatformTasks.Created(object("id", INTENT.toString()), true);
    });
    var input = parse("""
        {"values":{"task":{"title":"Correct status","targetKind":"action","targetId":"correct-status","timeZone":"UTC",
         "enabled":false,"capabilityContent":{"parameters":{"count":3},"runStartParameters":["requestedAt"]}}},
         "submittedFields":[]}
        """);
    http.perform(panel("create", object("kind", "draft", "id", "client-draft"), input).header("Idempotency-Key", INTENT))
        .andExpect(status().isCreated()).andExpect(jsonPath("$.data.id").value(INTENT.toString()));
    http.perform(panel("create", TARGET, input).header("Idempotency-Key", INTENT))
        .andExpect(status().isBadRequest()).andExpect(jsonPath("$.kind").value("refusal"));
  }

  @Test
  void draftCreationWithAgentTargetKindWritesCanonicalApplicationAgentsActivation() throws Exception {
    when(tasks.form(eq("agents"), any(), eq("zh-CN"))).thenReturn(parse("""
        {"values":{"agentId":"11111111-1111-4111-8111-111111111111","instruction":"检查异常指标"},
         "formRevision":"agents-v1","errors":[],"fields":[]}
        """));
    when(tasks.create(eq(INTENT), any(), eq("zh-CN"), eq(true))).thenAnswer(invocation -> {
      JsonNode body = invocation.getArgument(1);
      assertEquals(parse("""
          {"kind":"application","id":"agents","formRevision":"agents-v1",
           "values":{"agentId":"11111111-1111-4111-8111-111111111111","instruction":"检查异常指标"}}
          """), body.at("/content/activation"));
      return new PlatformTasks.Created(object("id", INTENT.toString()), true);
    });
    var input = parse("""
        {"values":{"agentId":"11111111-1111-4111-8111-111111111111","instruction":"检查异常指标",
          "task":{"title":"每日指标巡检","targetKind":"agent","timeZone":"UTC","enabled":true}},
         "submittedFields":[]}
        """);
    http.perform(panel("create", object("kind", "draft", "id", "client-draft"), input)
            .header("Idempotency-Key", INTENT).locale(Locale.SIMPLIFIED_CHINESE))
        .andExpect(status().isCreated()).andExpect(jsonPath("$.data.id").value(INTENT.toString()));
  }

  @Test
  void manualUsesCallerPreviewAndLocalizesTheReturnedWorkflowOutcome() throws Exception {
    when(tasks.manual(ID, INTENT, "zh-TW", true)).thenThrow(
        new ScheduleException(422, PreviewExecution.WRITE_CODE, PreviewExecution.WRITE_MESSAGE));
    http.perform(panel("run-now", TARGET, object()).header("Idempotency-Key", INTENT)
            .header(PreviewExecution.HEADER, "preview").locale(Locale.TAIWAN))
        .andExpect(status().isUnprocessableEntity()).andExpect(jsonPath("$.code").value(PreviewExecution.WRITE_CODE));

    when(tasks.manual(ID, INTENT, "zh-TW", false)).thenReturn(
        object("status", "completed", "taskId", ID, "snapshot", object("targetKind", "workflow")));
    http.perform(panel("run-now", TARGET, object()).header("Idempotency-Key", INTENT).locale(Locale.TAIWAN))
        .andExpect(status().isAccepted()).andExpect(jsonPath("$.message").value(
            LangServiceImpl.scheduleRunMessages("zh-TW").get("platformSchedules.runStatus.workflowStarted")));
  }

  @ParameterizedTest
  @CsvSource({
      "queued,runStatus.queued",
      "running,panelManagement.runStarted",
      "completed,runStatus.completed",
      "failed,runStatus.failed",
      "skipped,runStatus.skipped",
      "cancelled,runStatus.cancelled"
  })
  void manualReceiptUsesTheCallerCopyForTheReturnedState(String state, String key) throws Exception {
    when(tasks.manual(ID, INTENT, "fr", false)).thenReturn(
        object("status", state, "taskId", ID, "snapshot", object("targetKind", "action")));
    http.perform(panel("run-now", TARGET, object()).header("Idempotency-Key", INTENT).locale(Locale.FRENCH))
        .andExpect(status().isAccepted()).andExpect(jsonPath("$.data.status").value(state))
        .andExpect(jsonPath("$.message").isString())
        .andExpect(jsonPath("$.message").value(LangServiceImpl.scheduleRunMessages("fr").get("platformSchedules." + key)));
  }

  @ParameterizedTest
  @CsvSource({"create", "save"})
  void unsupportedTargetKindIsRefusedAsInvalidOptionWithoutWriting(String operation) throws Exception {
    var draft = "create".equals(operation);
    if (!draft) when(tasks.detail(ID)).thenReturn(object("id", ID, "title", "Existing trigger",
        "targetKind", "action", "targetId", "example-action", "content", object()));
    var input = object("values", object("task", object("title", "Mailbox", "timeZone", "UTC",
        "targetKind", "agentMailbox", "targetId", "mailbox-example")));
    if (!draft) input.put("revision", 7);
    http.perform(panel(operation, draft ? object("kind", "draft") : TARGET, input)
            .header("Idempotency-Key", INTENT))
        .andExpect(status().isUnprocessableEntity()).andExpect(jsonPath("$.kind").value("refusal"))
        .andExpect(jsonPath("$.code").value("FIELD_VALIDATION_FAILED"))
        .andExpect(jsonPath("$.errors[0].field").value("/task/targetKind"))
        .andExpect(jsonPath("$.errors[0].code").value("invalid_option"));
    verify(tasks, never()).create(any(), any(), anyString(), anyBoolean());
    verify(tasks, never()).update(anyString(), any(), anyString());
  }

  @Test
  void panelInputDiagnosticsUseOwnerCopyAndTheRestBoundaryKeepsItsOwnResponse() throws Exception {
    var panelCopy = LangServiceImpl.scheduleRunMessages("zh-CN");
    http.perform(panel("create", object("kind", "object"), object("values", object())).locale(Locale.SIMPLIFIED_CHINESE))
        .andExpect(status().isBadRequest())
        .andExpect(jsonPath("$.message").value(panelCopy.get("platformSchedules.panelInput.draft")));
    when(tasks.detail(ID)).thenReturn(object("id", ID));
    var malformed = object("values", object(), "revision", 1, "submittedFields", array().add("not-a-pointer"));
    http.perform(panel("save", TARGET, malformed).locale(Locale.SIMPLIFIED_CHINESE))
        .andExpect(status().isBadRequest())
        .andExpect(jsonPath("$.message").value(panelCopy.get("platformSchedules.panelInput.submittedField")));
    http.perform(post(TriggerPanelOperations.ROUTE + "/create").locale(Locale.SIMPLIFIED_CHINESE)
            .contentType(MediaType.APPLICATION_JSON).content("{"))
        .andExpect(status().isBadRequest()).andExpect(jsonPath("$.kind").value("refusal"))
        .andExpect(jsonPath("$.message").value(panelCopy.get("platformSchedules.panelInput.request")));
    http.perform(post("/platform/triggers").locale(Locale.SIMPLIFIED_CHINESE).header("Idempotency-Key", INTENT)
            .contentType(MediaType.APPLICATION_JSON).content("{"))
        .andExpect(status().isBadRequest()).andExpect(jsonPath("$.error.code").value("INVALID_REQUEST"))
        .andExpect(jsonPath("$.error.message").value("Invalid request"));
  }

  @Test
  void triggerLabelReadsUseStandardPostRecordEndpointAndSurfaceOwnerErrors() throws Exception {
    when(tasks.detail(ID)).thenReturn(object("id", ID, "title", "Inventory summary"));
    http.perform(post(TriggerPanelOperations.RECORD_PATH).contentType(MediaType.APPLICATION_JSON)
            .content(object("id", ID).toString()))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.success").value(true))
        .andExpect(jsonPath("$.data.title").value("Inventory summary"));
  }

  @ParameterizedTest
  @CsvSource({"401,UNAUTHENTICATED", "403,PERMISSION_DENIED", "404,TASK_NOT_FOUND", "503,DEPENDENCY_UNAVAILABLE"})
  void triggerLabelReadsReturnOwnerErrorCodeAndStatus(int statusCode, String code) throws Exception {
    when(tasks.detail(ID)).thenThrow(new ScheduleException(statusCode, code, "Unavailable"));
    http.perform(post(TriggerPanelOperations.RECORD_PATH).contentType(MediaType.APPLICATION_JSON)
            .content(object("id", ID).toString()))
        .andExpect(status().is(statusCode))
        .andExpect(jsonPath("$.error.code").value(code)).andExpect(jsonPath("$.error.message").value("Unavailable"));
  }

  @Test
  void lifecycleAndRemovalUseTheSameRevisionAndKeepTheLegacyDeleteStatus() throws Exception {
    var enabled = object("enabled", false, "revision", 7);
    var change = object("status", "PUBLISHED", "enabled", false, "revision", 8);
    when(tasks.enabled(ID, enabled, "fr")).thenReturn(object("id", ID));
    when(tasks.status(ID, change, "en")).thenReturn(object("id", ID));
    http.perform(panel("enabled", TARGET, enabled).locale(Locale.FRENCH))
        .andExpect(status().isOk()).andExpect(jsonPath("$.message").value(
            LangServiceImpl.scheduleRunMessages("fr").get("platformSchedules.panelManagement.disabled")));
    http.perform(panel("status", TARGET, change)).andExpect(status().isOk()).andExpect(jsonPath("$.data.id").value(ID));
    http.perform(panel("delete", TARGET, object("revision", 7))).andExpect(status().isOk())
        .andExpect(jsonPath("$.data.id").value(ID));
    verify(tasks).delete(ID, "\"7\"");
    http.perform(delete("/platform/triggers/{id}", ID).header("If-Match", "\"8\""))
        .andExpect(status().isNoContent());
    verify(tasks).delete(ID, "\"8\"");
  }

  @Test
  void saveRefusesOutOfBoundsFrequencyDirectlyBeforeCallingUpdate() throws Exception {
    var current = parse("""
        {"id":"legacy:correct status","targetKind":"action","targetId":"correct-status","title":"Correct status",
         "timeZone":"UTC","revision":8,"content":{"parameters":{"count":3}}}
        """);
    when(tasks.detail(ID)).thenReturn(current);
    var input = parse("""
        {"revision":7,"submittedFields":["/task/frequency"],
         "values":{"task":{"frequency":{"kind":"interval","every":1001,"unit":"hour"}}}}
        """);
    http.perform(panel("save", TARGET, input)).andExpect(status().isUnprocessableEntity())
        .andExpect(jsonPath("$.code").value("FIELD_VALIDATION_FAILED"))
        .andExpect(jsonPath("$.errors[0].field").value("/task/frequency/every"))
        .andExpect(jsonPath("$.errors[0].code").value("invalid_format"))
        .andExpect(jsonPath("$.errors[0].message").value("Must be at most 1000."));
    verify(tasks, never()).update(anyString(), any(), anyString());
  }

  @Test
  void knownDependencyFailureAndFieldRefusalRetainTheirClassification() throws Exception {
    var input = object("enabled", true, "revision", 7);
    when(tasks.enabled(ID, input, "en")).thenThrow(
        new ScheduleException(503, "DEPENDENCY_UNAVAILABLE", "Owner unavailable"),
        new ScheduleException(422, "FIELD_VALIDATION_FAILED", "Check the form", Map.of("fields",
            array().add(object("field", "/content/activation/values/instruction", "code", "required", "message", "Required")))));
    http.perform(panel("enabled", TARGET, input)).andExpect(status().isServiceUnavailable())
        .andExpect(jsonPath("$.kind").value("failure")).andExpect(jsonPath("$.code").value("DEPENDENCY_UNAVAILABLE"));
    http.perform(panel("enabled", TARGET, input)).andExpect(status().isUnprocessableEntity())
        .andExpect(jsonPath("$.kind").value("refusal")).andExpect(jsonPath("$.errors[0].field").value("/instruction"));
  }
}
