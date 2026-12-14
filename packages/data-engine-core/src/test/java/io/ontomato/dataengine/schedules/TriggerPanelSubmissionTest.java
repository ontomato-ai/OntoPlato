package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import org.junit.jupiter.api.Test;

class TriggerPanelSubmissionTest {
  private final PlatformTasks tasks = mock(PlatformTasks.class);

  @Test
  void partialSavePreservesPriorParametersAndTheSubmittedRevision() {
    var existing = parse("""
        {"id":"legacy:correct status","targetKind":"action","targetId":"correct-status",
         "revision":8,"title":"Correct status","timeZone":"UTC","executorId":"member-b",
         "content":{"parameters":{"count":3,"enabled":false},"runStartParameters":[]}}
        """);
    var input = parse("""
        {"values":{"ignored":"draft","task":{"capabilityContent":{"runStartParameters":["requestedAt"],
          "parameters":{"ignored":true}}}},"submittedFields":["/task/capabilityContent/runStartParameters"],"revision":7}
        """);
    var submission = TriggerPanelSubmission.prepare(tasks, existing, input, "en", key -> key);
    assertEquals(7, submission.body().get("revision").intValue());
    assertEquals(parse("""
        {"source":{"kind":"schedule"},"activation":{"kind":"action","id":"correct-status",
         "parameters":{"count":3,"enabled":false},"runStartParameters":["requestedAt"]}}
        """), submission.body().get("content"));
  }

  @Test
  void partialApplicationSaveUsesTheReplacementFormAndItsRevision() {
    var existing = parse("""
        {"id":"existing","targetKind":"application","appId":"operations","title":"Operations","timeZone":"UTC",
         "content":{"operation":"autotest","rounds":"3"}}
        """);
    var input = parse("""
        {"values":{"operation":"inspection","instruction":"Inspect the latest run"},
         "submittedFields":["/operation","/instruction"],"revision":2}
        """);
    when(tasks.form("operations", parse("""
        {"values":{"operation":"inspection","instruction":"Inspect the latest run","rounds":"3"},
         "changedField":null,"taskId":"existing","timeZone":"UTC"}
        """), "en")).thenReturn(parse("""
        {"values":{"operation":"inspection","instruction":"Inspect the latest run"},"formRevision":"new",
         "errors":[],"fields":[]}
        """));
    var submission = TriggerPanelSubmission.prepare(tasks, existing, input, "en", key -> key);
    assertEquals(parse("""
        {"kind":"application","id":"operations","formRevision":"new",
         "values":{"operation":"inspection","instruction":"Inspect the latest run"}}
        """), submission.body().at("/content/activation"));
  }

  @Test
  void validationRefusesBeforeWritingAndUsesThePanelFieldPath() {
    var input = parse("""
        {"values":{"task":{"title":" ","targetKind":"action","targetId":"correct-status","timeZone":"UTC"}}}
        """);
    var failure = assertThrows(ScheduleException.class,
        () -> TriggerPanelSubmission.prepare(tasks, object(), input, "zh-CN", key -> "此项必填。"));
    assertEquals("FIELD_VALIDATION_FAILED", failure.code);
    assertEquals(422, failure.getStatusCode().value());
    assertEquals(parse("""
        [{"field":"/task/title","code":"required","message":"此项必填。"}]
        """), failure.details.get("fields"));
    verifyNoInteractions(tasks);
  }

  @Test
  void draftProjectionPreservesEscapedKeysAndAnExplicitEmptySelection() {
    var values = object("a/b~", "value", "ignored", "draft", "task", object("title", "task"));
    assertEquals(object("a/b~", "value", "task", object()),
        TriggerPanelSubmission.project(object("values", values, "submittedFields", array().add("/a~1b~0")), key -> key));
    assertEquals(object("task", object()), TriggerPanelSubmission.project(object("values", values, "submittedFields", array()), key -> key));
  }

  @Test
  void draftErrorsApplySingleJavaValidationForTitleLimitFrequencyBoundsAndTargetKind() {
    var longTitle = "x".repeat(201);
    var appErrors = TriggerPanelSubmission.draftErrors(object(),
        object("task", object("title", longTitle, "targetKind", "application", "appId", "agents")), null, key -> key);
    assertEquals("/task/title", appErrors.at("/0/field").asText());
    assertEquals("value_too_long", appErrors.at("/0/code").asText());

    var actionErrors = TriggerPanelSubmission.draftErrors(object(),
        object("task", object("title", longTitle, "targetKind", "action", "targetId", "act-1")), null, key -> key);
    assertTrue(actionErrors.isEmpty());

    var freqErrors = TriggerPanelSubmission.draftErrors(object(),
        object("task", object("frequency", object("kind", "interval", "every", 1001, "unit", "hour"))),
        "/task/frequency", key -> "limit:{limit}");
    assertEquals("/task/frequency/every", freqErrors.at("/0/field").asText());
    assertEquals("invalid_format", freqErrors.at("/0/code").asText());
    assertEquals("limit:1000", freqErrors.at("/0/message").asText());

    var agentDraftErrors = TriggerPanelSubmission.draftErrors(object(),
        object("task", object("title", "Daily agent briefing", "targetKind", "agent")), null, key -> key);
    assertTrue(agentDraftErrors.isEmpty());

    var mailboxErrors = TriggerPanelSubmission.draftErrors(object(),
        object("task", object("targetKind", "agentMailbox")), "/task/targetKind", key -> key);
    assertEquals("/task/targetKind", mailboxErrors.at("/0/field").asText());
    assertEquals("invalid_option", mailboxErrors.at("/0/code").asText());
  }

  @Test
  void agentTargetKindNormalizesToApplicationAgentsPathOnCreateAndPartialSave() {
    var createInput = parse("""
        {"values":{"agentId":"11111111-1111-4111-8111-111111111111","instruction":"Summarize pending alerts",
          "task":{"title":"Daily alert summary","targetKind":"agent","timeZone":"UTC","enabled":true}}}
        """);
    when(tasks.form("agents", parse("""
        {"values":{"agentId":"11111111-1111-4111-8111-111111111111","instruction":"Summarize pending alerts"},
         "changedField":null,"taskId":null,"timeZone":"UTC"}
        """), "zh-CN")).thenReturn(parse("""
        {"values":{"agentId":"11111111-1111-4111-8111-111111111111","instruction":"Summarize pending alerts"},
         "formRevision":"agents-v1","errors":[],"fields":[]}
        """));
    var created = TriggerPanelSubmission.prepare(tasks, object(), createInput, "zh-CN", key -> key);
    assertTrue(created.enabled());
    assertEquals(parse("""
        {"kind":"application","id":"agents","formRevision":"agents-v1",
         "values":{"agentId":"11111111-1111-4111-8111-111111111111","instruction":"Summarize pending alerts"}}
        """), created.body().at("/content/activation"));

    var existing = parse("""
        {"id":"existing-agent-task","targetKind":"application","appId":"agents","title":"Daily alert summary",
         "timeZone":"UTC","content":{"agentId":"11111111-1111-4111-8111-111111111111","instruction":"Old"}}
        """);
    var partialInput = parse("""
        {"values":{"instruction":"Updated instruction"},"submittedFields":["/instruction"],"revision":3}
        """);
    when(tasks.form("agents", parse("""
        {"values":{"agentId":"11111111-1111-4111-8111-111111111111","instruction":"Updated instruction"},
         "changedField":null,"taskId":"existing-agent-task","timeZone":"UTC"}
        """), "zh-CN")).thenReturn(parse("""
        {"values":{"agentId":"11111111-1111-4111-8111-111111111111","instruction":"Updated instruction"},
         "formRevision":"agents-v1","errors":[],"fields":[]}
        """));
    var updated = TriggerPanelSubmission.prepare(tasks, existing, partialInput, "zh-CN", key -> key);
    assertEquals(parse("""
        {"kind":"application","id":"agents","formRevision":"agents-v1",
         "values":{"agentId":"11111111-1111-4111-8111-111111111111","instruction":"Updated instruction"}}
        """), updated.body().at("/content/activation"));
  }
}
