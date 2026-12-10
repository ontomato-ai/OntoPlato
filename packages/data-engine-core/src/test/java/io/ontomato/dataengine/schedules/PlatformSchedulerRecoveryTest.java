package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.array;
import static io.ontomato.dataengine.schedules.ScheduleJson.object;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.bean.trigger.Trigger;
import io.ontomato.dataengine.service.identity.ScheduleIdentity;
import io.ontomato.dataengine.service.identity.UserCredentials;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import java.time.Instant;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.transaction.support.TransactionTemplate;

class PlatformSchedulerRecoveryTest {
  private TaskStore store;
  private ScheduleApplications applications;
  private ScheduleIdentity identity;
  private UserCredentials credentials;
  private PlatformScheduler scheduler;

  @BeforeEach
  void setup() {
    store = mock(TaskStore.class);
    applications = mock(ScheduleApplications.class);
    identity = mock(ScheduleIdentity.class);
    credentials = mock(UserCredentials.class);
    scheduler = new PlatformScheduler(
        store,
        mock(TransactionTemplate.class),
        applications,
        mock(TriggerCapabilities.class),
        credentials,
        identity,
        mock(TaskMail.class));
  }

  @AfterEach
  void tearDown() {
    scheduler.stop();
  }

  @Test
  void unifiedRecoveryResumesAvailableApplicationToFutureSlotAndRespectsDomainIsolation() {
    var now = Instant.parse("2026-12-03T10:00:00Z");
    var recoveredA = appTrigger("t-a1", "domain-a", "agents", "application_unavailable", 2);
    var recoveredA2 = appTrigger("t-a2", "domain-a", "agents", "application_unavailable", 5);
    var uninstalledB = appTrigger("t-b1", "domain-b", "agents", "application_unavailable", 3);
    when(store.pausedWithCodes(PlatformScheduler.AUTO_RECOVERABLE_PAUSE_CODES))
        .thenReturn(List.of(recoveredA, recoveredA2, uninstalledB));
    when(applications.require("agents", "domain-a")).thenReturn(mock(ScheduleApplication.class));
    when(applications.require("agents", "domain-b"))
        .thenThrow(new ScheduleException(404, "APPLICATION_NOT_FOUND", "Not installed"));

    scheduler.resumeRecoveredPausedTriggers(now);

    var nextCaptor = ArgumentCaptor.forClass(Instant.class);
    verify(store).resumePaused(eq(recoveredA), eq("application_unavailable"), nextCaptor.capture());
    assertTrue(nextCaptor.getValue().isAfter(now));
    assertEquals(Instant.parse("2026-12-03T10:05:00Z"), nextCaptor.getValue());
    verify(store).resumePaused(eq(recoveredA2), eq("application_unavailable"), eq(Instant.parse("2026-12-03T10:05:00Z")));
    verify(store, never()).resumePaused(eq(uninstalledB), anyString(), any());
    // Cached per (domain, appId) within a single sweep.
    verify(applications, times(1)).require("agents", "domain-a");
    verify(applications, times(1)).require("agents", "domain-b");
    verifyNoInteractions(credentials);
  }

  @Test
  void unifiedRecoveryHandlesBothCreatorAndApplicationInOnePassAndIgnoresManualPauseCodes() {
    assertEquals(Set.of("creator_unavailable", "application_unavailable"),
        PlatformScheduler.AUTO_RECOVERABLE_PAUSE_CODES);

    var now = Instant.parse("2026-12-03T10:00:00Z");
    var activeUser = new UserDetail();
    activeUser.setId("alice");
    activeUser.setDomainId("sales");
    activeUser.setEnable(true);
    var disabledUser = new UserDetail();
    disabledUser.setId("bob");
    disabledUser.setDomainId("sales");
    disabledUser.setEnable(false);

    var creatorRecovered = appTrigger("t-creator-ok", "sales", "agents", "creator_unavailable", 1, "alice");
    var creatorStillDisabled = appTrigger("t-creator-off", "sales", "agents", "creator_unavailable", 1, "bob");
    var appRecovered = appTrigger("t-app-ok", "sales", "operations", "application_unavailable", 1, "alice");
    var manualPermission = appTrigger("t-perm", "sales", "agents", "permission_denied", 1, "alice");
    var manualTarget = appTrigger("t-target", "sales", "agents", "target_unavailable", 1, "alice");
    var manualChanged = appTrigger("t-changed", "sales", "agents", "definition_changed", 1, "alice");

    when(store.pausedWithCodes(PlatformScheduler.AUTO_RECOVERABLE_PAUSE_CODES))
        .thenReturn(List.of(
            creatorRecovered, creatorStillDisabled, appRecovered,
            manualPermission, manualTarget, manualChanged));
    when(identity.creator("sales", "alice")).thenReturn(activeUser);
    when(identity.creator("sales", "bob")).thenReturn(disabledUser);
    when(applications.require("operations", "sales")).thenReturn(mock(ScheduleApplication.class));

    scheduler.resumeRecoveredPausedTriggers(now);

    verify(store).resumePaused(eq(creatorRecovered), eq("creator_unavailable"), eq(Instant.parse("2026-12-03T10:05:00Z")));
    verify(store).resumePaused(eq(appRecovered), eq("application_unavailable"), eq(Instant.parse("2026-12-03T10:05:00Z")));
    verify(store, never()).resumePaused(eq(creatorStillDisabled), anyString(), any());
    verify(store, never()).resumePaused(eq(manualPermission), anyString(), any());
    verify(store, never()).resumePaused(eq(manualTarget), anyString(), any());
    verify(store, never()).resumePaused(eq(manualChanged), anyString(), any());
    verifyNoInteractions(credentials);
  }

  private static Trigger appTrigger(String id, String domain, String appId, String pauseCode, long revision) {
    return appTrigger(id, domain, appId, pauseCode, revision, "alice");
  }

  private static Trigger appTrigger(
      String id, String domain, String appId, String pauseCode, long revision, String executor) {
    var def = new TaskDefinition(
        "Title " + id,
        appId,
        object(
            "source", object("kind", "schedule"),
            "activation", object(
                "kind", "application",
                "id", appId,
                "formRevision", "v1",
                "values", object("agentId", "agent-1", "instruction", "hi"))),
        "v1",
        object("kind", "interval", "every", 5, "unit", "minute"),
        "UTC",
        null,
        null,
        "application",
        null);
    return new Trigger(
        id, domain, executor, executor, List.of(), null, Trigger.PUBLISHED, 1,
        def, null, array(), "en", true,
        new TaskStore.Failure(pauseCode, "Paused: " + pauseCode),
        null, null, revision, Instant.EPOCH, Instant.EPOCH);
  }
}
