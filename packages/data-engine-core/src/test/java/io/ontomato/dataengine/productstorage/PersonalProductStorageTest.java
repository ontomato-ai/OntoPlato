package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.applications.ApplicationShareLinks;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.service.MetricSettlementService;
import io.ontomato.dataengine.service.MetricSettlementService.PersonalMetric;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.QueryAccessService.Access;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.service.agent.OntologyAgentAccess;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.util.ApiKeyRequest;
import io.ontomato.dataengine.util.SaTokenSession;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.aop.framework.ProxyFactory;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.annotation.AnnotationTransactionAttributeSource;
import org.springframework.transaction.interceptor.TransactionInterceptor;
import org.springframework.web.server.ResponseStatusException;

class PersonalProductStorageTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final String HEADER = "X-Ontomato-Query-Service-Token";
    private static final String GET = "/internal/product-storage/personal/get";
    private static final String BODY = """
            {"domainId":"domain","keys":[{"kind":"PANEL","id":"panel"}],"includeDependencies":true}
            """;
    private final GovernedProductStore store = mock(GovernedProductStore.class);
    private final MetricViewDao metrics = mock(MetricViewDao.class);
    private final MetricSettlementService settlement = mock(MetricSettlementService.class);
    private final AuthorizationService authorization = mock(AuthorizationService.class);
    private final DomainMembershipSvc memberships = mock(DomainMembershipSvc.class);
    private final QueryAccessService.GrantUser user = new QueryAccessService.GrantUser("owner", "domain");

    @Test
    void personalHttpReadNeedsServiceTokenAndPositiveInteractiveOwnerIdentity() throws Exception {
        var permissions = mock(UserPermissionSvc.class);
        var identity = spy(new SaTokenIdentityService(permissions, memberships));
        doReturn(user).when(identity).getCurrentUser();
        doReturn(null).when(identity).getCurrentUserDataPermission();
        doReturn(null).when(identity).getCurrentCredentialExpiresAt();
        when(permissions.hasResolvedDomainMember("owner", "domain")).thenReturn(true);
        var queryAccess = new QueryAccessService(identity, permissions, mock(QueryGrantService.class));
        var controller = new GovernedProductStorageController(new WorkbenchServiceAuthentication("test"),
                identity, authorization, mock(GovernedProductStorageService.class), mock(GovernedProductGraph.class));
        ReflectionTestUtils.setField(controller, "queryAccess", queryAccess);
        ReflectionTestUtils.setField(controller, "personal",
                new PersonalProductStorage(store, metrics, settlement, authorization, mock(JdbcTemplate.class), memberships, JSON));
        var mvc = MockMvcBuilders.standaloneSetup(controller).build();

        var key = new Key("domain", Kind.PANEL, "panel");
        when(store.findPersonal(key, "owner")).thenReturn(row(Kind.PANEL, "panel", List.of()));
        try (var sessions = mockStatic(SaTokenSession.class)) {
            mvc.perform(post(GET).contentType(MediaType.APPLICATION_JSON).content(BODY))
                    .andExpect(status().isForbidden());
            mvc.perform(post(GET).header(HEADER, "test").contentType(MediaType.APPLICATION_JSON).content(BODY))
                    .andExpect(status().isForbidden());
            sessions.when(SaTokenSession::isInteractiveLogin).thenReturn(true);
            sessions.when(() -> SaTokenSession.currentInteractiveTokenFor("owner", "domain")).thenReturn("login");
            for (String narrowed : List.of(ApplicationShareLinks.HEADER, OntologyAgentAccess.AGENT_EXECUTION_HEADER,
                    "X-Ontomato-Caller", "X-Ontomato-Retrieval-Caller-Id")) {
                mvc.perform(post(GET).header(HEADER, "test").header(narrowed, "present")
                        .contentType(MediaType.APPLICATION_JSON).content(BODY)).andExpect(status().isForbidden());
            }
            mvc.perform(post(GET).header(HEADER, "test").header(PreviewExecution.HEADER, "preview")
                    .contentType(MediaType.APPLICATION_JSON).content(BODY)).andExpect(status().isForbidden());
            mvc.perform(post(GET).header(HEADER, "test").requestAttr(QueryGrantService.ATTRIBUTE,
                    new com.alibaba.fastjson2.JSONObject()).contentType(MediaType.APPLICATION_JSON).content(BODY))
                    .andExpect(status().isForbidden());
            mvc.perform(post(GET).header(HEADER, "test").with(request -> {
                ApiKeyRequest.bind(request, null, -1);
                return request;
            }).contentType(MediaType.APPLICATION_JSON).content(BODY)).andExpect(status().isForbidden());
            mvc.perform(post(GET).header(HEADER, "test").contentType(MediaType.APPLICATION_JSON).content(BODY))
                    .andExpect(status().isOk()).andExpect(jsonPath("$.items[0].scope").value("personal"))
                    .andExpect(jsonPath("$.items[0].ownerId").value("owner"))
                    .andExpect(jsonPath("$.items[0].personalDependencies").isArray());
            verify(store).findPersonal(key, "owner");
        }
    }

    @Test
    void metricExecutionOnlySelectsPersonalRowsForAnUnrestrictedInteractiveOwner() {
        var functions = mock(io.ontomato.dataengine.dao.FunctionDao.class);
        var service = new io.ontomato.dataengine.service.impl.MetricViewServiceImpl();
        ReflectionTestUtils.setField(service, "metricViewDao", metrics);
        ReflectionTestUtils.setField(service, "functionDao", functions);
        var metric = new io.ontomato.dataengine.bean.metricView.MetricView();
        metric.setId("metric");
        metric.setDomainId("domain");
        metric.setCreatedBy("owner");
        metric.setScope(io.ontomato.dataengine.bean.metricView.MetricView.SCOPE_PERSONAL);
        metric.setStatus(io.ontomato.dataengine.bean.metricView.MetricView.STATUS_PUBLISHED);
        var function = new io.ontomato.dataengine.bean.function.Function();
        function.setDomainId("domain");
        function.setOperation(io.ontomato.dataengine.bean.function.Function.OPERATION_READ);
        function.setScope(io.ontomato.dataengine.bean.function.Function.SCOPE_PERSONAL);
        when(metrics.queryPersonal("metric", "domain", "owner")).thenReturn(new Object[]{metric, "fn"});
        when(functions.queryPersonal("fn", "domain", "owner")).thenReturn(function);

        assertSame(metric, service.requireExecutableForAccess("metric", actor().withPersonalMetricAllowed(true)));
        var other = new QueryAccessService.GrantUser("other", "domain");
        var limit = new io.ontomato.dataengine.applications.ApplicationShareContext.Limit("domain", "share", java.util.Set.of());
        for (Access refused : List.of(
                actor(),
                actor().withPersonalMetricAllowed(true).withExecution("other", "owner"),
                new Access(user, null, null, null, null).withPersonalMetricAllowed(true),
                new Access(user, null, null, null, null, List.of(), io.ontomato.dataengine.service.ExecutionTarget.LIVE,
                        null, null, limit, "login", true).withPersonalMetricAllowed(true),
                new Access(other, null, null, null, null, List.of(), io.ontomato.dataengine.service.ExecutionTarget.LIVE,
                        null, null, AuthorizationService.CredentialLimit.UNRESTRICTED, "tk", true))) {
            assertEquals(404, assertThrows(ResponseStatusException.class,
                    () -> service.requireExecutableForAccess("metric", refused)).getStatusCode().value());
        }
        verify(metrics).queryPersonal("metric", "domain", "owner");
    }

    @Test
    void writesCanonicalMetricParametersAndRollsBackOnAnyBatchFailure() throws Exception {
        var source = new DriverManagerDataSource("jdbc:h2:mem:" + UUID.randomUUID()
                + ";MODE=PostgreSQL;DB_CLOSE_DELAY=-1", "sa", "");
        var jdbc = new JdbcTemplate(source);
        jdbc.execute("CREATE TABLE sys_domain_membership (id text, user_id text, domain_id text)");
        jdbc.execute("CREATE TABLE writes (id text, definition text)");
        var target = new PersonalProductStorage(store, metrics, settlement, authorization, jdbc, memberships, JSON);
        var factory = new ProxyFactory(target);
        factory.addAdvice(new TransactionInterceptor(new DataSourceTransactionManager(source),
                new AnnotationTransactionAttributeSource()));
        var service = (PersonalProductStorage) factory.getProxy();

        var canonical = new PersonalMetric("metric", "revision",
                com.alibaba.fastjson2.JSONObject.of("ownerId", "{{account.id}}", "year", 2026));
        doAnswer(call -> {
            jdbc.update("INSERT INTO writes(id) VALUES ('metric')");
            return canonical;
        }).doAnswer(call -> {
            jdbc.update("INSERT INTO writes(id) VALUES ('metric')");
            throw new java.io.IOException("Settlement could not finish");
        }).doAnswer(call -> {
            jdbc.update("INSERT INTO writes(id) VALUES ('metric')");
            return canonical;
        }).when(settlement).settlePersonalInTransaction(any(), any(), eq("en"));
        doAnswer(call -> jdbc.update("INSERT INTO writes VALUES ('projection', ?)", call.<String>getArgument(4)))
                .when(store).insertPersonal(any(), eq("owner"), any(), any(), anyString());
        var written = row(Kind.PROJECTION, "p", List.of(new Reference(TargetKind.METRIC, "metric", "metric")));
        when(store.findPersonal(new Key("domain", Kind.PROJECTION, "p"), "owner"))
                .thenReturn(null, written, null, written);
        Access actor = actor();
        var evidence = new PersonalProductStorage.Settlement("source", new PersonalProductStorage.Source(
                "session", "run", "artifact"), "Question", Map.of("kind", "files"), null, "receipt", null, null);
        var projection = new PersonalProductStorage.Write(Kind.PROJECTION, "p", "P", null, null,
                JSON.readTree("""
                    {"data":{"result":{"source":{"object":{"literal":{"className":"platform:MetricView",
                      "primaryKey":"personal-metric-ref:source"}}},"read":"result",
                      "params":{"ownerId":{"literal":"unverified"},"year":{"literal":1900},"unknown":{"literal":true}}}}}
                    """),
                List.of(new Reference(TargetKind.METRIC, "personal-metric-ref:source", "metric")));
        var invalid = new PersonalProductStorage.Write(Kind.PANEL, "panel", "P", null, null, JSON.nullNode(), List.of());
        assertThrows(ResponseStatusException.class,
                () -> service.batchUpsert(actor, new PersonalProductStorage.Batch("domain", List.of(projection, invalid),
                        List.of(evidence)), "en"));
        assertEquals(0, jdbc.queryForObject("SELECT count(*) FROM writes", Integer.class));
        assertThrows(java.io.IOException.class,
                () -> service.batchUpsert(actor, new PersonalProductStorage.Batch("domain", List.of(projection),
                        List.of(evidence)), "en"));
        assertEquals(0, jdbc.queryForObject("SELECT count(*) FROM writes", Integer.class));
        var result = service.batchUpsert(actor, new PersonalProductStorage.Batch("domain", List.of(projection),
                List.of(evidence)), "en");
        assertEquals(Map.of("source", "metric"), result.metricIds());
        var persisted = JSON.readTree(jdbc.queryForObject(
                "SELECT definition FROM writes WHERE id = 'projection'", String.class));
        assertEquals("metric", persisted.at("/data/result/source/object/literal/primaryKey").asText());
        assertEquals(JSON.readTree("""
                {"ownerId":{"literal":"{{account.id}}"},"year":{"literal":2026}}
                """), persisted.at("/data/result/params"));
        verify(store, times(2)).replaceReferences(new Key("domain", Kind.PROJECTION, "p"), written.references());
    }

    @Test
    void deletesOnlyExclusivePersonalDependencies() {
        var jdbc = mock(JdbcTemplate.class);
        var service = new PersonalProductStorage(store, metrics, settlement, authorization, jdbc, memberships, JSON);
        var exclusive = new Reference(TargetKind.PROJECTION, "exclusive", "member");
        var shared = new Reference(TargetKind.PROJECTION, "shared", "member");
        var publicProjection = new Reference(TargetKind.PROJECTION, "public", "member");
        var exclusiveMetric = new Reference(TargetKind.METRIC, "exclusive-metric", "metric");
        var sharedMetric = new Reference(TargetKind.METRIC, "shared-metric", "metric");
        var publicMetric = new Reference(TargetKind.METRIC, "public-metric", "metric");
        var panel = new Key("domain", Kind.PANEL, "panel");
        when(store.findPersonal(panel, "owner")).thenReturn(row(Kind.PANEL, "panel", List.of(exclusive, shared, publicProjection)));
        when(store.findPersonal(new Key("domain", Kind.PROJECTION, "exclusive"), "owner"))
                .thenReturn(row(Kind.PROJECTION, "exclusive", List.of(exclusiveMetric, sharedMetric, publicMetric)));
        when(store.findPersonal(new Key("domain", Kind.PROJECTION, "shared"), "owner"))
                .thenReturn(row(Kind.PROJECTION, "shared", List.of(sharedMetric)));
        when(store.hasPersonalReferrer("domain", "owner", new Reference(TargetKind.PROJECTION, "shared", ""))).thenReturn(true);
        when(store.hasPersonalReferrer("domain", "owner", new Reference(TargetKind.METRIC, "shared-metric", ""))).thenReturn(true);
        when(metrics.queryPersonal(eq("exclusive-metric"), eq("domain"), eq("owner")))
                .thenReturn(new Object[]{new io.ontomato.dataengine.bean.metricView.MetricView(), "fn"});
        when(metrics.queryPersonal(eq("shared-metric"), eq("domain"), eq("owner")))
                .thenReturn(new Object[]{new io.ontomato.dataengine.bean.metricView.MetricView(), "fn-shared"});
        when(jdbc.queryForList(contains("DELETE FROM metric_view WHERE scope = 'personal'"), eq(String.class),
                eq("domain"), eq("owner"), eq("exclusive-metric"), eq("domain"), eq("owner"))).thenReturn(List.of("fn"));

        var result = service.delete(actor(), new PersonalProductStorage.Delete("domain", Kind.PANEL, "panel", 1));
        assertEquals(List.of("panel", "exclusive", "exclusive-metric", "fn"),
                result.deleted().stream().map(PersonalProductStorage.DeletedAsset::id).toList());
        verify(store).deletePersonal(panel, "owner");
        verify(store).deletePersonal(new Key("domain", Kind.PROJECTION, "exclusive"), "owner");
        verify(store, times(2)).deletePersonal(any(), any());
    }

    private Access actor() {
        return new Access(user, null, null, null, null, List.of(), io.ontomato.dataengine.service.ExecutionTarget.LIVE,
                null, null, AuthorizationService.CredentialLimit.UNRESTRICTED, "login", true);
    }

    private static StoredRecord row(Kind kind, String id, List<Reference> references) {
        return new StoredRecord("domain", kind, id, "owner", List.of(), List.of(), null, id, "ACTIVE", 1, "1",
                "2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z", JSON.createObjectNode(), references, "personal");
    }
}
