package io.ontomato.dataengine.dao;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONObject;
import com.pgvector.PGvector;
import io.ontomato.dataengine.bean.VectorResource;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.bean.metricView.MetricViewBinding;
import io.ontomato.dataengine.service.MetricRecall;
import io.ontomato.dataengine.service.ai.EmbeddingService;
import io.ontomato.dataengine.service.vector.VectorRetrievalGate;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Set;
import java.util.function.Supplier;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Verifies that every vector recall entry isolates domains using different embedding dimensions
 * inside PostgreSQL / pgvector, even when rows of different dimensions coexist in the same table
 * and the planner falls back to sequential scans.
 */
class VectorRecallDomainIsolationPostgresTest extends PostgresTestDatabase {

    private static final float[] D1_QUERY = new float[] { 1f, 0f, 0f };
    private static final float[] D2_QUERY = new float[] { 1f, 0f, 0f, 0f };

    private TransactionTemplate transactions() {
        return new TransactionTemplate(new DataSourceTransactionManager(dataSource));
    }

    private EmbeddingService dualDomainEmbedding() {
        var embedding = mock(EmbeddingService.class);
        when(embedding.embedding(anyString(), eq("d1"))).thenReturn(D1_QUERY);
        when(embedding.embedding(anyString(), eq("d2"))).thenReturn(D2_QUERY);
        return embedding;
    }

    private VectorRetrievalGate passthroughGate() {
        var gate = mock(VectorRetrievalGate.class);
        when(gate.write(any(), any())).thenAnswer(call -> ((Supplier<?>) call.getArgument(1)).get());
        when(gate.read(any(), any())).thenAnswer(call -> ((Supplier<?>) call.getArgument(1)).get());
        return gate;
    }

    private List<String> explain(String sql, Object... args) {
        return jdbc.query("EXPLAIN " + sql, (rs, rowNum) -> rs.getString(1), args);
    }

    private void assertMaterializedScopePlan(List<String> plan) {
        String joined = String.join("\n", plan);
        assertTrue(joined.contains("CTE scoped"), "Query must materialize domain scope via CTE scoped:\n" + joined);
        assertTrue(joined.contains("CTE Scan on scoped"), "Outer distance step must read from CTE Scan on scoped:\n" + joined);
    }

    private MetricViewDao wireMetricViewDao() {
        MetricViewDao dao = wire(new MetricViewDao());
        ReflectionTestUtils.setField(dao, "assetLookupPolicy", (AssetLookupPolicy) (connection, table) -> true);
        ReflectionTestUtils.setField(dao, "embeddingService", dualDomainEmbedding());
        ReflectionTestUtils.setField(dao, "retrievalGate", passthroughGate());
        new MetricViewSchema(jdbc).initialize();
        jdbc.execute("CREATE TABLE function (id VARCHAR(64) PRIMARY KEY, domain_id VARCHAR(64), operation VARCHAR(32))");
        return dao;
    }

    private void insertMetric(MetricViewDao dao, String id, String domainId, String className,
            float[] metricVector, String bindingId, float[] bindingVector) {
        var function = new Function();
        function.setId("fn-" + id);
        function.setDomainId(domainId);
        function.setOperation(Function.OPERATION_READ);
        function.setParameters(List.of());
        if (className != null) {
            var param = new io.ontomato.dataengine.bean.function.Parameter();
            param.setName("cls");
            param.setType(className);
            function.setParameters(List.of(param));
        }

        var metric = new MetricView();
        metric.setId(id);
        metric.setName(id);
        metric.setDomainId(domainId);
        metric.setStatus(MetricView.STATUS_PUBLISHED);
        metric.setFunction(function);
        metric.setMatchQuestions(Set.of());
        metric.setBindings(new ArrayList<>());
        if (bindingId != null) {
            var binding = new MetricViewBinding();
            binding.setId(bindingId);
            binding.setName(bindingId);
            binding.setParameters(new JSONObject());
            binding.setMatchQuestions(Set.of());
            metric.getBindings().add(binding);
        }

        jdbc.update("INSERT INTO function(id, domain_id, operation) VALUES (?, ?, ?)",
                function.getId(), domainId, Function.OPERATION_READ);
        dao.save(metric);
        jdbc.update("UPDATE metric_view SET brief_vector = ?::vector WHERE id = ?",
                new PGvector(metricVector), id);
        if (className != null) {
            jdbc.update("UPDATE metric_view SET class_names = ? WHERE id = ?",
                    "," + className + ",", id);
        }
        if (bindingId != null) {
            jdbc.update("UPDATE metric_view_binding SET brief_vector = ?::vector WHERE id = ?",
                    new PGvector(bindingVector), bindingId);
        }
    }

    @Test
    void metricRecallIsolatesDifferentDimensionsAcrossDomains() {
        requireVectorExtension();
        MetricViewDao dao = wireMetricViewDao();

        insertMetric(dao, "m-d1-plain", "d1", null, new float[] { 1f, 0.1f, 0f }, null, null);
        insertMetric(dao, "m-d1-preset", "d1", null, new float[] { 0f, 1f, 0f },
                "b-d1-preset", new float[] { 1f, 0.2f, 0f });
        // Stale mismatched-width row in d1 must also be skipped safely by vector_dims guard.
        insertMetric(dao, "m-d1-stale", "d1", null, new float[] { 1f, 0f, 0f, 0f, 0f },
                "b-d1-stale", new float[] { 1f, 0f, 0f, 0f, 0f });

        insertMetric(dao, "m-d2-plain", "d2", null, new float[] { 1f, 0.1f, 0f, 0f }, null, null);
        insertMetric(dao, "m-d2-preset", "d2", null, new float[] { 0f, 1f, 0f, 0f },
                "b-d2-preset", new float[] { 1f, 0.2f, 0f, 0f });

        jdbc.execute("ANALYZE metric_view");
        jdbc.execute("ANALYZE metric_view_binding");
        jdbc.execute("ANALYZE function");

        Runnable verifyBothDomains = () -> {
            List<MetricRecall> d1Hits = dao.recall("orders count", "d1", 0.80, 50);
            assertEquals(List.of("m-d1-plain", "m-d1-preset"),
                    d1Hits.stream().map(MetricRecall::metricId).toList());
            assertNull(d1Hits.get(0).bindingId());
            assertEquals("b-d1-preset", d1Hits.get(1).bindingId());

            List<MetricRecall> d2Hits = dao.recall("orders count", "d2", 0.80, 50);
            assertEquals(List.of("m-d2-plain", "m-d2-preset"),
                    d2Hits.stream().map(MetricRecall::metricId).toList());
            assertNull(d2Hits.get(0).bindingId());
            assertEquals("b-d2-preset", d2Hits.get(1).bindingId());
        };

        verifyBothDomains.run();

        // Worst-case planner check: force sequential scans so any cross-domain operator pushdown would fail.
        transactions().executeWithoutResult(status -> {
            jdbc.execute("SET LOCAL enable_indexscan = off");
            jdbc.execute("SET LOCAL enable_bitmapscan = off");
            verifyBothDomains.run();
        });

        assertTrue(dao.recall("orders count", "   ", 0.80, 50).isEmpty());

        assertMaterializedScopePlan(explain(MetricViewDao.recallSql(),
                MetricView.STATUS_PUBLISHED, Function.OPERATION_READ, "d1", D1_QUERY.length,
                MetricView.STATUS_PUBLISHED, Function.OPERATION_READ, "d1", D1_QUERY.length,
                new PGvector(D1_QUERY), 0.80, 50));
    }

    @Test
    void metricFindIsolatesDifferentDimensionsAcrossDomains() {
        requireVectorExtension();
        MetricViewDao dao = wireMetricViewDao();

        insertMetric(dao, "mv-d1", "d1", "Order", new float[] { 1f, 0.1f, 0f }, null, null);
        insertMetric(dao, "mv-d1-stale", "d1", "Order", new float[] { 1f, 0f, 0f, 0f, 0f }, null, null);
        insertMetric(dao, "mv-d2", "d2", "Order", new float[] { 1f, 0.1f, 0f, 0f }, null, null);

        Runnable verifyBothDomains = () -> {
            List<String> d1All = dao.find("orders", null, 10, 0, "d1").stream()
                    .map(row -> ((MetricView) row[0]).getId()).toList();
            assertEquals(List.of("mv-d1"), d1All);

            List<String> d1Class = dao.find("orders", "Order", 10, 0, "d1").stream()
                    .map(row -> ((MetricView) row[0]).getId()).toList();
            assertEquals(List.of("mv-d1"), d1Class);

            List<String> d2All = dao.find("orders", null, 10, 0, "d2").stream()
                    .map(row -> ((MetricView) row[0]).getId()).toList();
            assertEquals(List.of("mv-d2"), d2All);

            List<String> d2Class = dao.find("orders", "Order", 10, 0, "d2").stream()
                    .map(row -> ((MetricView) row[0]).getId()).toList();
            assertEquals(List.of("mv-d2"), d2Class);
        };

        verifyBothDomains.run();
        transactions().executeWithoutResult(status -> {
            jdbc.execute("SET LOCAL enable_indexscan = off");
            jdbc.execute("SET LOCAL enable_bitmapscan = off");
            verifyBothDomains.run();
        });

        assertTrue(dao.find("orders", null, 10, 0, null).isEmpty());
        assertTrue(dao.find("orders", null, 10, 0, " ").isEmpty());

        assertMaterializedScopePlan(explain(MetricViewDao.findSql(false),
                MetricView.STATUS_PUBLISHED, "d1", D1_QUERY.length, new PGvector(D1_QUERY), 10));
        assertMaterializedScopePlan(explain(MetricViewDao.findSql(true),
                MetricView.STATUS_PUBLISHED, "%,Order,%", "d1", D1_QUERY.length, new PGvector(D1_QUERY), 10));
    }

    @Test
    void actionFindIsolatesDifferentDimensionsAcrossDomains() {
        requireVectorExtension();
        ActionDao dao = wire(new ActionDao());
        ReflectionTestUtils.setField(dao, "assetLookupPolicy", (AssetLookupPolicy) (connection, table) -> true);
        ReflectionTestUtils.setField(dao, "embeddingService", dualDomainEmbedding());
        ReflectionTestUtils.setField(dao, "retrievalGate", passthroughGate());
        dao.initIndex();

        jdbc.update("INSERT INTO action (id, name, description, origin, function_id, status, class_names, domain_id, "
                + "create_timestamp, modify_timestamp, adopted, brief, brief_vector) "
                + "VALUES (?, ?, ?, 'USER', ?, ?, ?, ?, 1000, 1000, true, 'brief', ?::vector)",
                "act-d1", "Approve Order", "desc", "fn-d1", Action.STATUS_PUBLISHED, ",Order,", "d1",
                new PGvector(new float[] { 1f, 0.1f, 0f }));
        jdbc.update("INSERT INTO action (id, name, description, origin, function_id, status, class_names, domain_id, "
                + "create_timestamp, modify_timestamp, adopted, brief, brief_vector) "
                + "VALUES (?, ?, ?, 'USER', ?, ?, ?, ?, 1000, 1000, true, 'brief', ?::vector)",
                "act-d1-stale", "Stale Action", "desc", "fn-d1-stale", Action.STATUS_PUBLISHED, ",Order,", "d1",
                new PGvector(new float[] { 1f, 0f, 0f, 0f, 0f }));
        jdbc.update("INSERT INTO action (id, name, description, origin, function_id, status, class_names, domain_id, "
                + "create_timestamp, modify_timestamp, adopted, brief, brief_vector) "
                + "VALUES (?, ?, ?, 'USER', ?, ?, ?, ?, 1000, 1000, true, 'brief', ?::vector)",
                "act-d2", "Cancel Order", "desc", "fn-d2", Action.STATUS_PUBLISHED, ",Order,", "d2",
                new PGvector(new float[] { 1f, 0.1f, 0f, 0f }));

        Runnable verifyBothDomains = () -> {
            List<String> d1All = dao.find("approve", null, 10, 0, "d1").stream()
                    .map(row -> ((Action) row[0]).getId()).toList();
            assertEquals(List.of("act-d1"), d1All);

            List<String> d1Class = dao.find("approve", "Order", 10, 0, "d1").stream()
                    .map(row -> ((Action) row[0]).getId()).toList();
            assertEquals(List.of("act-d1"), d1Class);

            List<String> d2All = dao.find("cancel", null, 10, 0, "d2").stream()
                    .map(row -> ((Action) row[0]).getId()).toList();
            assertEquals(List.of("act-d2"), d2All);

            List<String> d2Class = dao.find("cancel", "Order", 10, 0, "d2").stream()
                    .map(row -> ((Action) row[0]).getId()).toList();
            assertEquals(List.of("act-d2"), d2Class);
        };

        verifyBothDomains.run();
        transactions().executeWithoutResult(status -> {
            jdbc.execute("SET LOCAL enable_indexscan = off");
            jdbc.execute("SET LOCAL enable_bitmapscan = off");
            verifyBothDomains.run();
        });

        assertTrue(dao.find("approve", null, 10, 0, null).isEmpty());
        assertTrue(dao.find("approve", null, 10, 0, " ").isEmpty());

        assertMaterializedScopePlan(explain(ActionDao.findSql(false),
                Action.STATUS_PUBLISHED, "d1", D1_QUERY.length, new PGvector(D1_QUERY), 10));
        assertMaterializedScopePlan(explain(ActionDao.findSql(true),
                Action.STATUS_PUBLISHED, "%,Order,%", "d1", D1_QUERY.length, new PGvector(D1_QUERY), 10));
    }

    @Test
    void knowledgeFindIsolatesDifferentDimensionsAcrossDomains() {
        requireVectorExtension();
        KnowledgeDao dao = wire(new KnowledgeDao());
        ReflectionTestUtils.setField(dao, "embeddingService", dualDomainEmbedding());
        ReflectionTestUtils.setField(dao, "retrievalGate", passthroughGate());
        dao.initIndex();

        dao.insertKnowledge("k-d1", "d1", "D1 Approved", "body d1", List.of("tag"), 0, 1, new Date(1000));
        dao.insertKnowledge("k-d1-draft", "d1", "D1 Draft", "body draft", List.of("tag"), 0, 0, new Date(1000));
        dao.insertKnowledge("k-d1-stale", "d1", "D1 Stale", "body stale", List.of("tag"), 0, 1, new Date(1000));
        jdbc.update("UPDATE knowledgeindex SET knowledge_vector = ?::vector WHERE knowledge_id = ?",
                new PGvector(new float[] { 1f, 0f, 0f, 0f, 0f }), "k-d1-stale");
        dao.insertKnowledge("k-d2", "d2", "D2 Approved", "body d2", List.of("tag"), 0, 1, new Date(1000));

        Runnable verifyBothDomains = () -> {
            List<String> d1Ids = dao.findKnowledge("question", 10, "d1").stream()
                    .map(KnowledgeEntity::getKnowledgeID).toList();
            assertEquals(List.of("k-d1"), d1Ids);

            List<String> d2Ids = dao.findKnowledge("question", 10, "d2").stream()
                    .map(KnowledgeEntity::getKnowledgeID).toList();
            assertEquals(List.of("k-d2"), d2Ids);
        };

        verifyBothDomains.run();
        transactions().executeWithoutResult(status -> {
            jdbc.execute("SET LOCAL enable_indexscan = off");
            jdbc.execute("SET LOCAL enable_bitmapscan = off");
            verifyBothDomains.run();
        });

        assertTrue(dao.findKnowledge("question", 10, null).isEmpty());
        assertTrue(dao.findKnowledge("question", 10, " ").isEmpty());

        assertMaterializedScopePlan(explain(KnowledgeDao.searchSql(),
                "d1", D1_QUERY.length, new PGvector(D1_QUERY), 10));
    }

    @Test
    void vectorResourceFindIsolatesDifferentDimensionsAcrossDomainsAndUnderSeqScan() {
        requireVectorExtension();
        VectorResourceDao dao = wire(new VectorResourceDao());
        ReflectionTestUtils.setField(dao, "embeddingService", dualDomainEmbedding());
        ReflectionTestUtils.setField(dao, "retrievalGate", passthroughGate());
        TransactionTemplate tx = transactions();
        ReflectionTestUtils.setField(dao, "transactions", tx);

        String tableD1 = "vector-_doc-text-d1";
        String tableD2 = "vector-_doc-text-d2";
        for (String table : List.of(tableD1, tableD2)) {
            jdbc.execute("CREATE TABLE \"" + table + "\" (id VARCHAR(64) PRIMARY KEY, brief TEXT, path VARCHAR(512), "
                    + "class_name VARCHAR(256), attr_name VARCHAR(256), object_id VARCHAR(256), file_name TEXT, brief_vector vector)");
        }
        jdbc.update("INSERT INTO \"" + tableD1 + "\" VALUES ('r-d1', 'b', 'p', '/doc', 'text', 'o1', 'a.txt', ?::vector)",
                new PGvector(new float[] { 1f, 0.1f, 0f }));
        // Mixed-dimension row in the same table (e.g. rebuild transition) must not break search even on seq scan.
        jdbc.update("INSERT INTO \"" + tableD1 + "\" VALUES ('r-d1-other-dim', 'b', 'p', '/doc', 'text', 'o2', 'b.txt', ?::vector)",
                new PGvector(new float[] { 1f, 0f, 0f, 0f }));
        jdbc.update("INSERT INTO \"" + tableD2 + "\" VALUES ('r-d2', 'b', 'p', '/doc', 'text', 'o3', 'c.txt', ?::vector)",
                new PGvector(new float[] { 1f, 0.1f, 0f, 0f }));

        dao.ensureVectorIndex(tableD1, D1_QUERY.length);
        dao.ensureVectorIndex(tableD2, D2_QUERY.length);

        Runnable verifyBothDomains = () -> {
            assertEquals(List.of("r-d1"),
                    dao.find("q", 5, "/doc", "text", "d1").stream().map(VectorResource::getId).toList());
            assertEquals(List.of("r-d2"),
                    dao.find("q", 5, "/doc", "text", "d2").stream().map(VectorResource::getId).toList());
        };

        verifyBothDomains.run();
        tx.executeWithoutResult(status -> {
            jdbc.execute("SET LOCAL enable_indexscan = off");
            jdbc.execute("SET LOCAL enable_bitmapscan = off");
            verifyBothDomains.run();
        });
    }
}
