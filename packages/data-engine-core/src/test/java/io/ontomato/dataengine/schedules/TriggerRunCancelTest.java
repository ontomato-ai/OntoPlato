package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.array;
import static io.ontomato.dataengine.schedules.ScheduleJson.object;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import io.ontomato.dataengine.service.authorization.DomainCoauthorValidator;
import io.ontomato.dataengine.bean.trigger.Trigger;
import io.ontomato.dataengine.service.authorization.AuthorizationService.CredentialLimit;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.RoleResolution;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitions;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.identity.ScheduleIdentity;
import io.ontomato.dataengine.service.identity.UserCredentials;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.SimpleTransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;

class TriggerRunCancelTest {
  @Test
  void taskStoreCancelClearsErrorColumnsAndSetsFinishedTime() {
    var jdbc = mock(JdbcTemplate.class);
    var store = new TaskStore(jdbc, null);
    var runId = UUID.randomUUID();
    when(jdbc.update(any(String.class), eq(runId))).thenReturn(1);

    assertTrue(store.cancel(runId));

    var sql = ArgumentCaptor.forClass(String.class);
    verify(jdbc).update(sql.capture(), eq(runId));
    String normalized = sql.getValue().replaceAll("\\s+", " ").trim();
    assertTrue(normalized.contains("status='cancelled'"), normalized);
    assertTrue(normalized.contains("error_code=NULL"), normalized);
    assertTrue(normalized.contains("error_message=NULL"), normalized);
    assertTrue(normalized.contains("finished_at=now()"), normalized);
    assertFalse(normalized.contains("error_code='cancelled'"), normalized);
  }

  @Test
  void cancelledRunExposesNoErrorOnCancelResponseRunHistoryAndTriggerList() {
    var store = mock(TaskStore.class);
    var identities = mock(SaTokenIdentityService.class);
    var definitions = mock(CapabilityDefinitions.class);
    var capabilities = mock(TriggerCapabilities.class);
    var txManager = mock(PlatformTransactionManager.class);
    when(txManager.getTransaction(any())).thenReturn(new SimpleTransactionStatus());

    var tasks = new PlatformTasks(
        store, identities, mock(ScheduleIdentity.class), mock(UserCredentials.class),
        mock(ScheduleApplications.class), capabilities, definitions, new TransactionTemplate(txManager), mock(DomainCoauthorValidator.class));
    ReflectionTestUtils.setField(tasks, "configuredZone", "Asia/Shanghai");

    var user = new UserDetail();
    user.setId("admin");
    user.setDomainId("tenant");
    user.setEnable(true);
    when(identities.getCurrentUser()).thenReturn(user);
    var subject = new SubjectContext(
        new VerifiedIdentity("tenant", "admin", CredentialLimit.UNRESTRICTED),
        new RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), true),
        Map.of(), Set.of(), Set.of());
    when(definitions.subject(user)).thenReturn(subject);
    when(definitions.canRead(any(), any())).thenReturn(true);
    when(definitions.allows(any(), any())).thenReturn(true);

    var definition = new TaskDefinition(
        "Queued event trigger",
        null,
        object("source", object("kind", "event", "ingress", object("kind", "http")),
            "activation", object("kind", "workflow", "id", "wf-1", "inputs", object())),
        null,
        object("kind", "event"),
        "UTC",
        null,
        null,
        "workflow",
        "wf-1");
    var trigger = new Trigger(
        "trig-cancel", "tenant", "admin", "admin", List.of(), "admin", Trigger.PUBLISHED, 1,
        definition, null, array(), "en", true, null, null, null, 1L,
        Instant.parse("2026-12-15T00:00:00Z"), Instant.parse("2026-12-15T00:00:00Z"));
    var snapshot = new TaskStore.Snapshot("tenant", "admin", definition, array(), "en", 1L, "admin", 1, null);
    var runId = UUID.randomUUID();
    var startedAt = Instant.parse("2026-12-15T01:00:00Z");
    var finishedAt = Instant.parse("2026-12-15T01:00:03Z");
    var queued = new TaskStore.Run(
        runId, "trig-cancel", snapshot, "http", "queued",
        null, startedAt, null, null, null, null, null, null, null, null, null, null);
    var cancelled = new TaskStore.Run(
        runId, "trig-cancel", snapshot, "http", "cancelled",
        null, startedAt, finishedAt, null, null, null, null, null, null, null, null, null);

    when(store.get("trig-cancel", false)).thenReturn(trigger);
    when(store.get("trig-cancel", true)).thenReturn(trigger);
    when(store.run(runId)).thenReturn(queued, queued, cancelled);
    when(store.cancel(runId)).thenReturn(true);
    when(store.candidates("tenant", null, null, null)).thenReturn(List.of(trigger));
    when(store.history(trigger, "admin", null, null, 21)).thenReturn(List.of(cancelled));
    when(store.runViews(List.of("trig-cancel"), "admin"))
        .thenReturn(List.of(new TaskStore.RunViews("trig-cancel", null, null, null, cancelled)));
    when(capabilities.names("tenant", List.of(trigger)))
        .thenReturn(new TriggerCapabilities.Names(Map.of(), Map.of("wf-1", "Review flow")));

    var cancelledWire = tasks.cancel("trig-cancel", runId, object("reason", "No longer needed"), "en");
    verify(store).cancel(runId);
    assertEquals("cancelled", cancelledWire.get("status").asText());
    assertTrue(cancelledWire.get("error").isNull());
    assertEquals(finishedAt.toString(), cancelledWire.get("finishedAt").asText());

    var historyRun = tasks.history(subject, "trig-cancel", null, 20).at("/runs/0");
    assertEquals("cancelled", historyRun.get("status").asText());
    assertTrue(historyRun.get("error").isNull());
    assertEquals(finishedAt.toString(), historyRun.get("finishedAt").asText());

    var list = tasks.list(subject, null, null, null, false);
    var lastRun = list.at("/tasks/0/lastRun");
    assertEquals("cancelled", lastRun.get("status").asText());
    assertTrue(lastRun.get("error").isNull());
    assertEquals(finishedAt.toString(), lastRun.get("finishedAt").asText());

    var panelRows = tasks.panelRows(subject, null, null, null, null, null);
    var panelLastRun = panelRows.getFirst().task().get("lastRun");
    assertEquals("cancelled", panelLastRun.get("status").asText());
    assertTrue(panelLastRun.get("error").isNull());
    assertEquals(finishedAt.toString(), panelLastRun.get("finishedAt").asText());
  }
}
