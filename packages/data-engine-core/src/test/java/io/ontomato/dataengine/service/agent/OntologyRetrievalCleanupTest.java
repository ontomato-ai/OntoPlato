package io.ontomato.dataengine.service.agent;

import io.ontomato.dataengine.episteme.EpistemeReadService;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.*;
import io.ontomato.dataengine.service.agent.OntologyAgentStore.Owner;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.TimeUnit;
import java.util.function.Supplier;
import org.awaitility.Awaitility;
import org.junit.jupiter.api.*;
import org.slf4j.LoggerFactory;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;

class OntologyRetrievalCleanupTest {
  private static final String SESSION = "11111111-1111-1111-1111-111111111111";
  private static final String RUN = "22222222-2222-2222-2222-222222222222";
  private static final Owner OWNER = new Owner("fixture-user", "fixture-domain");

  private FakeStore store;
  private AgentRuntimeClient runtime;
  private QueryGrantService grants;
  private QueryJobService jobs;
  private RetrievalResults results;
  private AgentChannelChanges changes;
  private OntologyRetrievalService retrieval;
  private Logger retrievalLogger;
  private ListAppender<ILoggingEvent> warnings;

  @BeforeEach
  void setUp() {
    store = new FakeStore();
    runtime = mock(AgentRuntimeClient.class);
    grants = mock(QueryGrantService.class);
    jobs = mock(QueryJobService.class);
    results = mock(RetrievalResults.class);
    changes = mock(AgentChannelChanges.class);
    doAnswer(invocation -> {
          store.delivered = true;
          return null;
        })
        .when(results)
        .publish(anyString(), anyString(), any(), any());
    retrieval =
        new OntologyRetrievalService(
            store,
            runtime,
            mock(OntologyAgentDefinitions.class),
            mock(OntologyQueryService.class),
            grants,
            mock(QueryOutputService.class),
            jobs,
            mock(QueryQualityService.class),
            mock(OntologyAgentAccess.class),
            results,
            mock(AgentChannelRuns.class),
            changes,
            mock(RetrieverAccess.class), mock(EpistemeReadService.class),
            mock(io.ontomato.dataengine.episteme.EpistemeSpaceAccess.class));
    retrievalLogger = (Logger) LoggerFactory.getLogger(OntologyRetrievalService.class);
    warnings = new ListAppender<>();
    warnings.start();
    retrievalLogger.addAppender(warnings);
  }

  @AfterEach
  void tearDown() {
    retrieval.shutdown();
    retrievalLogger.detachAppender(warnings);
    warnings.stop();
  }

  @Test
  void absentRuntimeSessionSettlesCancellationWithoutWarningsOrRepeatedPolling() throws Exception {
    store.runtimeAdmitted = true;
    store.cancelRequested = true;
    store.open = false;
    when(runtime.run(OWNER.domainId(), RUN)).thenThrow(AgentHttpException.missing());
    when(runtime.status(OWNER.domainId(), RUN)).thenThrow(AgentHttpException.missing());
    when(runtime.json(eq(OWNER.domainId()), eq(RUN), contains("/cancel"), eq("POST"), any(), isNull()))
        .thenThrow(AgentHttpException.missing());

    retrieval.recover();

    Awaitility.await()
        .atMost(5, TimeUnit.SECONDS)
        .until(() -> store.cancelConfirmed && store.delivered);
    int cancelCallsAfterSettle = mockingDetails(runtime).getInvocations().size();

    // Once confirmed and delivered, subsequent recovery sweeps do not touch the runtime again.
    for (int i = 0; i < 5; i++) retrieval.recover();
    assertEquals(cancelCallsAfterSettle, mockingDetails(runtime).getInvocations().size());
    assertTrue(store.cancelConfirmed);
    assertTrue(store.delivered);
    assertNull(store.admissionError);
    assertEquals(0, warningCount());
    verify(grants, atLeastOnce()).revoke(OWNER.domainId(), RUN);
  }

  @Test
  void preAdmissionCancelWithMissingSessionPublishesCancelledWithoutAdmissionError() throws Exception {
    store.runtimeAdmitted = false;
    store.cancelRequested = true;
    store.open = false;
    when(runtime.run(OWNER.domainId(), RUN)).thenThrow(AgentHttpException.missing());
    when(runtime.json(eq(OWNER.domainId()), eq(RUN), contains("/cancel"), eq("POST"), any(), isNull()))
        .thenThrow(AgentHttpException.missing());

    retrieval.recover();

    Awaitility.await()
        .atMost(5, TimeUnit.SECONDS)
        .until(() -> store.cancelConfirmed && store.delivered);
    assertNull(store.admissionError);
    assertEquals(0, warningCount());
    verify(runtime, never()).status(anyString(), anyString());
    verify(results)
        .publish(
            eq(SESSION),
            eq(RUN),
            eq(OWNER),
            argThat(data -> "Retriever cancelled before admission".equals(data.getString("error"))));
  }

  @Test
  void transientCancelFailureBacksOffAndWarnsOncePerCause() throws Exception {
    store.runtimeAdmitted = true;
    store.cancelRequested = true;
    store.open = false;
    when(runtime.run(OWNER.domainId(), RUN))
        .thenThrow(new AgentHttpException(503, "DEPENDENCY_UNAVAILABLE", "Runtime unavailable"));
    when(runtime.json(eq(OWNER.domainId()), eq(RUN), contains("/cancel"), eq("POST"), any(), isNull()))
        .thenThrow(new AgentHttpException(503, "DEPENDENCY_UNAVAILABLE", "Runtime unavailable"));

    retrieval.recover();

    Awaitility.await().atMost(5, TimeUnit.SECONDS).until(() -> warningCount() == 1);
    assertFalse(store.cancelConfirmed);
    verify(runtime, times(1))
        .json(eq(OWNER.domainId()), eq(RUN), contains("/cancel"), eq("POST"), any(), isNull());

    // Repeated recovery ticks inside the backoff window must not call runtime or warn again.
    for (int i = 0; i < 5; i++) retrieval.recover();
    Thread.sleep(50);
    assertEquals(1, warningCount());
    verify(runtime, times(1))
        .json(eq(OWNER.domainId()), eq(RUN), contains("/cancel"), eq("POST"), any(), isNull());
  }

  private long warningCount() {
    return warnings.list.stream().filter(event -> event.getLevel() == Level.WARN).count();
  }

  private static final class FakeStore extends OntologyAgentStore {
    volatile boolean open = true;
    volatile boolean runtimeAdmitted;
    volatile boolean cancelRequested;
    volatile boolean cancelConfirmed;
    volatile boolean delivered;
    volatile String admissionError;

    FakeStore() {
      super(mock(JdbcTemplate.class), mock(PlatformTransactionManager.class));
    }

    @Override
    public <T> T transaction(Supplier<T> operation) {
      return operation.get();
    }

    @Override
    public int update(String sql, Object... values) {
      if (sql.contains("cancel_confirmed=true")) cancelConfirmed = true;
      if (sql.contains("runtime_admitted=true")) runtimeAdmitted = true;
      if (sql.contains("admission_error=?")) admissionError = (String) values[0];
      if (sql.contains("open=false")) open = false;
      return 1;
    }

    @Override
    public void closeRun(String sessionId, String id, Owner owner) {
      open = false;
      cancelRequested = true;
    }

    @Override
    public List<JSONObject> rows(String sql, Object... values) {
      if (sql.contains("admission_error IS NOT NULL")) return List.of();
      if (sql.contains("ontology_retrieval_outputs")) return List.of();
      if (sql.contains("FROM ontology_agent_runs r JOIN")) {
        boolean needsRecovery =
            admissionError == null
                && (open
                    || !delivered
                    || (cancelRequested && !cancelConfirmed));
        if (!needsRecovery) return List.of();
        return List.of(row());
      }
      return List.of();
    }

    @Override
    public JSONObject run(String session, String id, Owner owner) {
      return row();
    }

    private JSONObject row() {
      var row = new JSONObject();
      row.put("id", RUN);
      row.put("session_id", SESSION);
      row.put("user_id", OWNER.userId());
      row.put("domain_id", OWNER.domainId());
      row.put("external", false);
      row.put("open", open);
      row.put("runtime_admitted", runtimeAdmitted);
      row.put("cancel_requested", cancelRequested);
      row.put("cancel_confirmed", cancelConfirmed);
      row.put("deadline", Instant.now().plusSeconds(60).toString());
      row.put("request", JSONObject.of("agentChannel", false));
      return row;
    }
  }
}
