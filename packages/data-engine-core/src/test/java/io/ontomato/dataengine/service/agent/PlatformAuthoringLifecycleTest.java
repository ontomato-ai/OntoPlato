package io.ontomato.dataengine.service.agent;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.ResourceAccessException;

class PlatformAuthoringLifecycleTest {
  @Test
  void renewActiveSandboxesExtendsRunningAndUnavailableRunsAndLetsStoppedOrMissingRunsExpire() {
    var store = mock(OntologyAgentStore.class);
    var runtime = mock(GovernanceRuntimeClient.class);
    var operations = mock(GenerationOperations.class);
    var service = new PlatformAuthoringService(
        store, runtime, null, operations, null, null, null, null, null, null, null, null, null, null);

    String runningId = UUID.randomUUID().toString();
    String unreachableId = UUID.randomUUID().toString();
    String stoppedId = UUID.randomUUID().toString();
    String missingId = UUID.randomUUID().toString();
    String sessionId = UUID.randomUUID().toString();

    when(store.rows(contains("FROM ontology_platform_authoring_runs"))).thenReturn(List.of(
        JSONObject.of("run_id", runningId, "session_id", sessionId, "domain_id", "d", "sandbox_id", "sb-running"),
        JSONObject.of("run_id", unreachableId, "session_id", sessionId, "domain_id", "d", "sandbox_id", "sb-unreachable"),
        JSONObject.of("run_id", stoppedId, "session_id", sessionId, "domain_id", "d", "sandbox_id", "sb-stopped"),
        JSONObject.of("run_id", missingId, "session_id", sessionId, "domain_id", "d", "sandbox_id", "sb-missing")));

    when(runtime.status("d", sessionId, runningId)).thenReturn(JSONObject.of("status", "running"));
    when(runtime.status("d", sessionId, unreachableId)).thenThrow(new ResourceAccessException("workbench restarting"));
    when(runtime.status("d", sessionId, stoppedId)).thenReturn(JSONObject.of("status", "stopped"));
    when(runtime.status("d", sessionId, missingId)).thenThrow(
        HttpClientErrorException.create(HttpStatus.NOT_FOUND, "Not Found", HttpHeaders.EMPTY, new byte[0], null));

    long before = System.currentTimeMillis();
    service.renewActiveSandboxes();

    verify(operations).extendSandbox(eq("sb-running"), eq("d"),
        longThat(deadline -> deadline >= before + PlatformAuthoringService.SANDBOX_LEASE_MS - 1_000));
    verify(operations).extendSandbox(eq("sb-unreachable"), eq("d"),
        longThat(deadline -> deadline >= before + PlatformAuthoringService.UNKNOWN_STATUS_GRACE_MS - 1_000));
    verify(operations, never()).extendSandbox(eq("sb-stopped"), anyString(), anyLong());
    verify(operations, never()).extendSandbox(eq("sb-missing"), anyString(), anyLong());
  }

  @Test
  void stoppedRunRejectsAuthoringImmediatelyEvenWhenCloseNotificationWasMissed() {
    var store = mock(OntologyAgentStore.class);
    var runtime = mock(GovernanceRuntimeClient.class);
    var operations = mock(GenerationOperations.class);
    var identity = mock(SaTokenIdentityService.class);
    var permissions = mock(UserPermissionSvc.class);
    var service = new PlatformAuthoringService(
        store, runtime, null, operations, null, null, null, identity, permissions, null, null, null, null, null);

    String runId = UUID.randomUUID().toString();
    String sessionId = UUID.randomUUID().toString();
    var run = new PlatformAuthoringService.Run(
        runId, sessionId, new OntologyAgentStore.Owner("u", "d"), "u", List.of(), JSONObject.of("kind", "live"));
    when(runtime.status("d", sessionId, runId)).thenReturn(JSONObject.of("status", "stopped", "stopReason", "stop"));

    var error = assertThrows(AgentHttpException.class,
        () -> service.operate("action", "context", run, new JSONObject(), "en"));
    assertEquals(409, error.status());
    assertEquals("RUN_CLOSED", error.code());
  }

  @Test
  void runningAuthoringHasNoTenMinuteRunDeadlineWhenCredentialHasNoExpiry() throws Exception {
    var store = mock(OntologyAgentStore.class);
    var runtime = mock(GovernanceRuntimeClient.class);
    var operations = mock(GenerationOperations.class);
    var identity = mock(SaTokenIdentityService.class);
    var permissions = mock(UserPermissionSvc.class);
    var ontology = mock(io.ontomato.dataengine.service.OntologyQueryService.class);
    var service = new PlatformAuthoringService(
        store, runtime, null, operations, null, ontology, null, identity, permissions, null, null, null, null, null);

    String runId = UUID.randomUUID().toString();
    String sessionId = UUID.randomUUID().toString();
    var run = new PlatformAuthoringService.Run(
        runId, sessionId, new OntologyAgentStore.Owner("u", "d"), "u", List.of(), JSONObject.of("kind", "live"));
    when(runtime.status("d", sessionId, runId)).thenReturn(JSONObject.of("status", "running"));
    when(identity.getCurrentCredentialExpiresAt()).thenReturn(null);
    var permission = new UserDataPermission();
    permission.setFullData(true);
    when(permissions.getDataPermission("u", "d")).thenReturn(permission);
    when(store.rows(contains("SELECT closed FROM ontology_platform_authoring_runs"), any())).thenReturn(List.of());
    when(ontology.rule(any(QueryAccessService.Access.class))).thenReturn(java.util.Map.of("classDef", List.of()));
    when(ontology.knowledge(any(), any(QueryAccessService.Access.class))).thenReturn(List.of());

    var response = (JSONObject) service.operate("metric-view", "context", run, new JSONObject(), "en");
    assertNotNull(response.get("ontology"));
  }
}
