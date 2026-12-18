package io.ontomato.dataengine.dao;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.service.authorization.DomainCoauthorValidator;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences;
import io.ontomato.dataengine.service.FunctionPackage;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import io.ontomato.dataengine.service.impl.ActionServiceImpl;
import io.ontomato.dataengine.service.scheduling.OntologyScheduleReferences;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.test.util.ReflectionTestUtils;

/**
 * Verifies same-transaction Action deletion and unreferenced write Function cleanup against PostgreSQL.
 */
class ActionDeleteFunctionPostgresTest extends PostgresTestDatabase {
    private static final String DOMAIN = "d1";
    private static final QueryAccessService.GrantUser OPERATOR = new QueryAccessService.GrantUser("user-1", DOMAIN);

    private record Harness(
            ActionServiceImpl service,
            ActionDao actionDao,
            FunctionDao functionDao,
            MetricViewDao metricViewDao) {}

    private Harness setupHarness() throws IOException {
        requireVectorExtension();
        FunctionDao.ensureSchema(jdbc);
        new MetricViewSchema(jdbc).initialize();
        ActionDao actionDao = wire(new ActionDao());

        actionDao.initIndex();
        String triggersSql = new ClassPathResource("triggers.sql").getContentAsString(StandardCharsets.UTF_8);
        for (String statement : triggersSql.split(";")) {
            if (!statement.isBlank()) jdbc.execute(statement);
        }

        FunctionDao functionDao = FunctionDao.fromJdbc(jdbc);
        ReflectionTestUtils.setField(actionDao, "functions", functionDao);

        MetricViewDao metricViewDao = wire(new MetricViewDao());


        var scheduledReferences = new OntologyScheduleReferences(jdbc);
        var langService = mock(LangService.class);
        when(langService.get(anyString(), anyString())).thenAnswer(call -> call.getArgument(1));
        var store = new OntologyAgentStore(jdbc, new DataSourceTransactionManager(dataSource));

        var service = new ActionServiceImpl(mock(DomainCoauthorValidator.class));
        ReflectionTestUtils.setField(service, "store", store);
        ReflectionTestUtils.setField(service, "actionDao", actionDao);
        ReflectionTestUtils.setField(service, "functionDao", functionDao);
        ReflectionTestUtils.setField(service, "metricViewDao", metricViewDao);
        ReflectionTestUtils.setField(service, "scheduledReferences", scheduledReferences);
        ReflectionTestUtils.setField(service, "productReferences", mock(CoreAssetProductReferences.class));
        ReflectionTestUtils.setField(service, "langService", langService);
        ReflectionTestUtils.setField(service, "authorization", mock(ActionAuthorization.class));
        return new Harness(service, actionDao, functionDao, metricViewDao);
    }

    private void insertFunction(String id, String origin, String operation) {
        jdbc.update(
                "INSERT INTO function(id, name, origin, operation, domain_id, published) VALUES (?, ?, ?, ?, ?, ?)",
                id, "fn-" + id, origin, operation, DOMAIN, false);
    }

    private void insertAction(String id, String functionId, String status, boolean adopted, long modifyTimestamp) {
        jdbc.update(
                "INSERT INTO action(id, name, origin, function_id, status, domain_id, adopted, create_timestamp, modify_timestamp) "
                        + "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                id, "action-" + id, Action.ORIGIN_USER, functionId, status, DOMAIN, adopted, modifyTimestamp, modifyTimestamp);
    }

    private int count(String table, String id) {
        return jdbc.queryForObject("SELECT COUNT(*) FROM " + table + " WHERE id = ?", Integer.class, id);
    }

    @Test
    void deleteRemovesActionAndUnreferencedWriteFunctionInOneTransaction() throws Exception {
        var h = setupHarness();
        Function function = new Function();
        function.setId("fn-sole");
        function.setName("fn-sole");
        function.setOrigin(Function.ORIGIN_USER);
        function.setOperation(Function.OPERATION_WRITE);
        function.setDomainId(DOMAIN);
        function.setFiles(List.of(new FunctionFile(FunctionPackage.ENTRY_PATH, "# ontomato-python:2\nprint(1)")));
        function.setParameters(List.of());

        Action action = new Action();
        action.setId("act-sole");
        action.setName("Sole Action");
        action.setOrigin(Action.ORIGIN_USER);
        action.setStatus(Action.STATUS_PENDING_REVIEW);
        action.setDomainId(DOMAIN);
        action.setCreatedBy("user-1");
        action.setAdopted(true);
        action.setFunction(function);
        h.actionDao().saveDraft(action, "en");

        assertEquals(1, count("action", "act-sole"));
        assertEquals(1, count("function", "fn-sole"));

        h.service().delete("act-sole", "en", OPERATOR);

        assertEquals(0, count("action", "act-sole"));
        assertEquals(0, count("function", "fn-sole"));

        // Legacy API-created write functions with NULL origin are also removed when unreferenced.
        insertFunction("fn-null-origin", null, Function.OPERATION_WRITE);
        insertAction("act-null-origin", "fn-null-origin", Action.STATUS_PUBLISHED, true, 1_000L);

        h.service().delete("act-null-origin", "en", OPERATOR);

        assertEquals(0, count("action", "act-null-origin"));
        assertEquals(0, count("function", "fn-null-origin"));
    }

    @Test
    void deletePreservesSharedFunctionUntilLastReferencingActionIsDeleted() throws Exception {
        var h = setupHarness();
        insertFunction("fn-shared", Function.ORIGIN_USER, Function.OPERATION_WRITE);
        insertAction("act-1", "fn-shared", Action.STATUS_PUBLISHED, true, 1_000L);
        insertAction("act-2", "fn-shared", Action.STATUS_PENDING_REVIEW, true, 1_000L);

        h.service().delete("act-1", "en", OPERATOR);

        assertEquals(0, count("action", "act-1"));
        assertEquals(1, count("action", "act-2"));
        assertEquals(1, count("function", "fn-shared"));

        h.service().delete("act-2", "en", OPERATOR);

        assertEquals(0, count("action", "act-2"));
        assertEquals(0, count("function", "fn-shared"));
    }

    @Test
    void deletePreservesFunctionReferencedByMetricViewOrSystemOrReadOperation() throws Exception {
        var h = setupHarness();

        // MetricView referencing the same function
        insertFunction("fn-metric", Function.ORIGIN_USER, Function.OPERATION_WRITE);
        insertAction("act-with-mv", "fn-metric", Action.STATUS_PENDING_REVIEW, true, 1_000L);
        jdbc.update(
                "INSERT INTO metric_view(id, name, origin, type, function_id, status, domain_id, previously_published) "
                        + "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                "mv-1", "metric-1", MetricView.ORIGIN_USER, "GENERAL", "fn-metric",
                MetricView.STATUS_PUBLISHED, DOMAIN, true);

        h.service().delete("act-with-mv", "en", OPERATOR);
        assertEquals(0, count("action", "act-with-mv"));
        assertEquals(1, count("function", "fn-metric"));

        // System function must never be cascade-deleted
        insertFunction("fn-system", Function.ORIGIN_SYSTEM, Function.OPERATION_WRITE);
        insertAction("act-with-sysfn", "fn-system", Action.STATUS_PENDING_REVIEW, true, 1_000L);

        h.service().delete("act-with-sysfn", "en", OPERATOR);
        assertEquals(0, count("action", "act-with-sysfn"));
        assertEquals(1, count("function", "fn-system"));

        // Non-write function must never be cascade-deleted by action deletion
        insertFunction("fn-read", Function.ORIGIN_USER, Function.OPERATION_READ);
        insertAction("act-with-readfn", "fn-read", Action.STATUS_PENDING_REVIEW, true, 1_000L);

        h.service().delete("act-with-readfn", "en", OPERATOR);
        assertEquals(0, count("action", "act-with-readfn"));
        assertEquals(1, count("function", "fn-read"));

        // Action referenced by a scheduled trigger is refused, preserving both action and function
        insertFunction("fn-triggered", Function.ORIGIN_USER, Function.OPERATION_WRITE);
        insertAction("act-triggered", "fn-triggered", Action.STATUS_PUBLISHED, true, 1_000L);
        jdbc.update(
                "INSERT INTO trigger_def(id, domain_id, creator_id, executor_id, target_kind, target_id, title, "
                        + "content, summary, frequency, time_zone, locale) "
                        + "VALUES (?, ?, ?, ?, 'action', ?, ?, '{}'::jsonb, '{}'::jsonb, '{}'::jsonb, 'UTC', 'en')",
                "trg-1", DOMAIN, "user-1", "user-1", "act-triggered", "Trigger 1");

        OwnerRefusal refusal = assertThrows(
                OwnerRefusal.class, () -> h.service().delete("act-triggered", "en", OPERATOR));
        assertEquals("ACTION_REFERENCED", refusal.code());
        assertEquals(1, count("action", "act-triggered"));
        assertEquals(1, count("function", "fn-triggered"));
    }

    @Test
    void expiredCleanupRemovesUnclaimedActionAndUnreferencedFunction() throws Exception {
        var h = setupHarness();
        insertFunction("fn-expired", Function.ORIGIN_USER, Function.OPERATION_WRITE);
        insertAction("act-expired", "fn-expired", Action.STATUS_PENDING_REVIEW, false, 1_000L);

        ReflectionTestUtils.invokeMethod(
                h.service(), "deleteExpiredUnpublishedAction", "act-expired", DOMAIN, 100_000L, 10_000L);

        assertEquals(0, count("action", "act-expired"));
        assertEquals(0, count("function", "fn-expired"));
    }

    @Test
    void transactionRollsBackActionDeletionWhenFunctionDeletionFails() throws Exception {
        var h = setupHarness();
        insertFunction("fn-fail", Function.ORIGIN_USER, Function.OPERATION_WRITE);
        insertAction("act-fail", "fn-fail", Action.STATUS_PENDING_REVIEW, true, 1_000L);

        FunctionDao failingFunctionDao = spy(h.functionDao());
        doThrow(new IllegalStateException("simulated function delete failure"))
                .when(failingFunctionDao).delete("fn-fail");
        ReflectionTestUtils.setField(h.service(), "functionDao", failingFunctionDao);

        assertThrows(IllegalStateException.class, () -> h.service().delete("act-fail", "en", OPERATOR));

        assertEquals(1, count("action", "act-fail"));
        assertEquals(1, count("function", "fn-fail"));
    }
}
