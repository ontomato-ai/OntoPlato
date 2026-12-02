package io.ontomato.dataengine.dao;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.bean.metricView.MetricViewBinding;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.ai.EmbeddingService;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitionTestSupport;
import io.ontomato.dataengine.service.impl.MetricViewServiceImpl;
import io.ontomato.dataengine.service.scheduling.OntologyScheduleReferences;
import io.ontomato.dataengine.service.vector.VectorRetrievalGate;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import java.util.function.Supplier;
import org.junit.jupiter.api.Test;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.test.util.ReflectionTestUtils;

/**
 * Verifies same-transaction MetricView deletion and unreferenced Function cleanup against PostgreSQL.
 */
class MetricViewDeleteFunctionPostgresTest extends PostgresTestDatabase {
    private static final String DOMAIN = "d1";

    private record Harness(
            MetricViewServiceImpl service,
            MetricViewDao metricViewDao,
            FunctionDao functionDao,
            ActionDao actionDao) {}

    private Harness setupHarness() throws IOException {
        requireVectorExtension();
        FunctionDao.ensureSchema(jdbc);
        new MetricViewSchema(jdbc).initialize();
        ActionDao actionDao = wire(new ActionDao());
        ReflectionTestUtils.setField(actionDao, "assetLookupPolicy", (AssetLookupPolicy) (connection, table) -> true);
        actionDao.initIndex();
        String triggersSql = new ClassPathResource("triggers.sql").getContentAsString(StandardCharsets.UTF_8);
        for (String statement : triggersSql.split(";")) {
            if (!statement.isBlank()) jdbc.execute(statement);
        }

        MetricViewDao metricViewDao = wire(new MetricViewDao());
        ReflectionTestUtils.setField(metricViewDao, "assetLookupPolicy", (AssetLookupPolicy) (connection, table) -> true);
        var embedding = mock(EmbeddingService.class);
        when(embedding.embedding(anyString(), eq(DOMAIN))).thenReturn(new float[] { 1, 0 });
        ReflectionTestUtils.setField(metricViewDao, "embeddingService", embedding);
        var gate = mock(VectorRetrievalGate.class);
        when(gate.write(eq(DOMAIN), any())).thenAnswer(call -> ((Supplier<?>) call.getArgument(1)).get());
        when(gate.read(eq(DOMAIN), any())).thenAnswer(call -> ((Supplier<?>) call.getArgument(1)).get());
        ReflectionTestUtils.setField(metricViewDao, "retrievalGate", gate);

        FunctionDao functionDao = FunctionDao.fromJdbc(jdbc);
        var scheduledTasks = new OntologyScheduleReferences(jdbc);
        var langService = mock(LangService.class);
        when(langService.get(anyString(), anyString())).thenAnswer(call -> call.getArgument(1));

        var service = new MetricViewServiceImpl();
        ReflectionTestUtils.setField(service, "transactionManager", new DataSourceTransactionManager(dataSource));
        ReflectionTestUtils.setField(service, "metricViewDao", metricViewDao);
        ReflectionTestUtils.setField(service, "functionDao", functionDao);
        ReflectionTestUtils.setField(service, "actionDao", actionDao);
        ReflectionTestUtils.setField(service, "scheduledTasks", scheduledTasks);
        ReflectionTestUtils.setField(service, "langService", langService);
        ReflectionTestUtils.setField(service, "definitions",
                CapabilityDefinitionTestSupport.allowedDefinitions(DOMAIN, "user-1"));
        return new Harness(service, metricViewDao, functionDao, actionDao);
    }

    private void insertFunction(String id, String origin, String operation) {
        jdbc.update(
                "INSERT INTO function(id, name, origin, operation, domain_id, published) VALUES (?, ?, ?, ?, ?, ?)",
                id, "fn-" + id, origin, operation, DOMAIN, false);
    }

    private void saveMetric(MetricViewDao dao, String metricId, String functionId, boolean withBinding) {
        var function = new Function();
        function.setId(functionId);
        function.setDomainId(DOMAIN);
        function.setOperation(Function.OPERATION_READ);
        function.setParameters(List.of());

        var metric = new MetricView();
        metric.setId(metricId);
        metric.setName("metric-" + metricId);
        metric.setOrigin(MetricView.ORIGIN_USER);
        metric.setStatus(MetricView.STATUS_PUBLISHED);
        metric.setDomainId(DOMAIN);
        metric.setCreatedBy("user-1");
        metric.setFunction(function);
        metric.setMatchQuestions(Set.of());
        metric.setBindings(new ArrayList<>());
        if (withBinding) {
            var binding = new MetricViewBinding();
            binding.setId("binding-" + metricId);
            binding.setName("Default");
            binding.setParameters(JSONObject.of("k", "v"));
            binding.setMatchQuestions(Set.of());
            metric.getBindings().add(binding);
        }
        dao.save(metric);
    }

    private int count(String table, String id) {
        return jdbc.queryForObject("SELECT COUNT(*) FROM " + table + " WHERE id = ?", Integer.class, id);
    }

    @Test
    void deleteRemovesMetricBindingsAndUnreferencedFunctionInOneTransaction() throws Exception {
        var h = setupHarness();
        insertFunction("fn-sole", Function.ORIGIN_USER, Function.OPERATION_READ);
        saveMetric(h.metricViewDao(), "mv-sole", "fn-sole", true);

        assertEquals(1, count("metric_view", "mv-sole"));
        assertEquals(1, count("metric_view_binding", "binding-mv-sole"));
        assertEquals(1, count("function", "fn-sole"));

        h.service().delete("mv-sole", DOMAIN, "en");

        assertEquals(0, count("metric_view", "mv-sole"));
        assertEquals(0, count("metric_view_binding", "binding-mv-sole"));
        assertEquals(0, count("function", "fn-sole"));
    }

    @Test
    void deletePreservesSharedFunctionUntilLastReferencingMetricIsDeleted() throws Exception {
        var h = setupHarness();
        insertFunction("fn-shared", Function.ORIGIN_USER, Function.OPERATION_READ);
        saveMetric(h.metricViewDao(), "mv-1", "fn-shared", true);
        saveMetric(h.metricViewDao(), "mv-2", "fn-shared", true);

        h.service().delete("mv-1", DOMAIN, "en");

        assertEquals(0, count("metric_view", "mv-1"));
        assertEquals(0, count("metric_view_binding", "binding-mv-1"));
        assertEquals(1, count("metric_view", "mv-2"));
        assertEquals(1, count("metric_view_binding", "binding-mv-2"));
        assertEquals(1, count("function", "fn-shared"));

        h.service().delete("mv-2", DOMAIN, "en");

        assertEquals(0, count("metric_view", "mv-2"));
        assertEquals(0, count("metric_view_binding", "binding-mv-2"));
        assertEquals(0, count("function", "fn-shared"));
    }

    @Test
    void deletePreservesFunctionReferencedByLegacyMetricRowActionOrSystemOrigin() throws Exception {
        var h = setupHarness();

        // Legacy metric_view row (type != 'GENERAL') referencing the same function
        insertFunction("fn-legacy", Function.ORIGIN_USER, Function.OPERATION_READ);
        saveMetric(h.metricViewDao(), "mv-general", "fn-legacy", false);
        jdbc.update(
                "INSERT INTO metric_view(id, name, origin, type, function_id, status, domain_id, previously_published) "
                        + "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                "mv-legacy", "legacy", MetricView.ORIGIN_USER, "LEGACY", "fn-legacy",
                MetricView.STATUS_PUBLISHED, DOMAIN, true);

        h.service().delete("mv-general", DOMAIN, "en");
        assertEquals(0, count("metric_view", "mv-general"));
        assertEquals(1, count("function", "fn-legacy"));

        // Action referencing the same function
        insertFunction("fn-action", Function.ORIGIN_USER, Function.OPERATION_READ);
        saveMetric(h.metricViewDao(), "mv-with-action", "fn-action", false);
        jdbc.update(
                "INSERT INTO action(id, name, origin, function_id, status, domain_id) VALUES (?, ?, ?, ?, ?, ?)",
                "act-1", "action-1", "USER", "fn-action", "PUBLISHED", DOMAIN);

        h.service().delete("mv-with-action", DOMAIN, "en");
        assertEquals(0, count("metric_view", "mv-with-action"));
        assertEquals(1, count("function", "fn-action"));

        // System function must never be cascade-deleted
        insertFunction("fn-system", Function.ORIGIN_SYSTEM, Function.OPERATION_READ);
        saveMetric(h.metricViewDao(), "mv-with-sysfn", "fn-system", false);

        h.service().delete("mv-with-sysfn", DOMAIN, "en");
        assertEquals(0, count("metric_view", "mv-with-sysfn"));
        assertEquals(1, count("function", "fn-system"));
    }

    @Test
    void transactionRollsBackMetricDeletionWhenFunctionDeletionFails() throws Exception {
        var h = setupHarness();
        insertFunction("fn-fail", Function.ORIGIN_USER, Function.OPERATION_READ);
        saveMetric(h.metricViewDao(), "mv-fail", "fn-fail", true);

        FunctionDao failingFunctionDao = spy(h.functionDao());
        doThrow(new IllegalStateException("simulated function delete failure"))
                .when(failingFunctionDao).delete("fn-fail");
        ReflectionTestUtils.setField(h.service(), "functionDao", failingFunctionDao);

        assertThrows(IllegalStateException.class, () -> h.service().delete("mv-fail", DOMAIN, "en"));

        assertEquals(1, count("metric_view", "mv-fail"));
        assertEquals(1, count("metric_view_binding", "binding-mv-fail"));
        assertEquals(1, count("function", "fn-fail"));
    }
}
