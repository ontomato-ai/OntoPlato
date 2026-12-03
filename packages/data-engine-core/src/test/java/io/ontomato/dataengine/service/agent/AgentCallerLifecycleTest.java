package io.ontomato.dataengine.service.agent;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.identity.ScheduleIdentity;
import java.sql.Timestamp;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;

class AgentCallerLifecycleTest {
  @Test
  void openAndRestoreCarryNoSyntheticTenMinuteDeadlineAndOmitExpiresAtForWorkbench() {
    var jdbc = mock(JdbcTemplate.class);
    var identities = mock(ScheduleIdentity.class);
    var identity = mock(SaTokenIdentityService.class);
    var retrieverAccess = mock(RetrieverAccess.class);
    doCallRealMethod().when(identities).hostOwner(anyString());
    var user = new QueryAccessService.GrantUser("u", "d");
    when(identity.getCurrentUser()).thenReturn(user);
    when(identity.getCurrentCredentialExpiresAt()).thenReturn(null);
    when(identities.creator("d", "u")).thenReturn(user);

    String id = UUID.randomUUID().toString();
    when(jdbc.queryForMap(contains("FROM ontology_retrieval_callers"), eq(UUID.fromString(id))))
        .thenReturn(Map.of("user_id", "u", "domain_id", "d"));

    var callers = new AgentCaller(jdbc, identities, identity, retrieverAccess);
    var opened = callers.open(id);
    assertEquals(JSONObject.of("id", id, "domainId", "d"), opened);
    verify(jdbc).update(contains("INSERT INTO ontology_retrieval_callers"),
        eq(UUID.fromString(id)), eq("u"), eq("d"), isNull());

    // External channel context with null credential expiry also stores NULL deadline (no 10-minute default).
    String extId = UUID.randomUUID().toString();
    when(jdbc.queryForMap(contains("FROM ontology_retrieval_callers"), eq(UUID.fromString(extId))))
        .thenReturn(Map.of("user_id", "u", "domain_id", "d"));
    var extContext = new OntologyAgentAccess.Context(
        new OntologyAgentStore.Owner("u", "d"), null, null, "api-key", "en", null, null);
    callers.open(extId, extContext);
    verify(jdbc).update(contains("INSERT INTO ontology_retrieval_callers"),
        eq(UUID.fromString(extId)), eq("u"), eq("d"), isNull());

    // Restore succeeds with NULL deadline and workbench() omits expiresAt.
    var row = new HashMap<String, Object>();
    row.put("user_id", "u");
    row.put("domain_id", "d");
    row.put("deadline", null);
    when(jdbc.queryForList(contains("SELECT user_id,domain_id,deadline"), eq(UUID.fromString(id)), eq("d")))
        .thenReturn(List.of(row));
    var actor = callers.restore(opened, "d");
    assertNull(actor.expiresAt());
    var wb = callers.workbench(opened, "d", false);
    assertEquals(JSONObject.of("userId", "u", "domainId", "d"), wb);
    assertFalse(wb.containsKey("expiresAt"));
  }

  @Test
  void restoreStillRejectsAnExpiredOriginalCredentialDeadline() {
    var jdbc = mock(JdbcTemplate.class);
    var identities = mock(ScheduleIdentity.class);
    var identity = mock(SaTokenIdentityService.class);
    var retrieverAccess = mock(RetrieverAccess.class);
    String id = UUID.randomUUID().toString();
    var row = new HashMap<String, Object>();
    row.put("user_id", "u");
    row.put("domain_id", "d");
    row.put("deadline", new Timestamp(System.currentTimeMillis() - 1_000));
    when(jdbc.queryForList(contains("SELECT user_id,domain_id,deadline"), eq(UUID.fromString(id)), eq("d")))
        .thenReturn(List.of(row));

    var callers = new AgentCaller(jdbc, identities, identity, retrieverAccess);
    var denied = assertThrows(AgentHttpException.class,
        () -> callers.restore(JSONObject.of("id", id, "domainId", "d"), "d"));
    assertEquals(403, denied.status());
    assertEquals("CALLER_EXPIRED", denied.code());
  }
}
