package io.ontomato.dataengine.dao;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertNotSame;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.util.Map;

import org.junit.jupiter.api.Test;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.support.TransactionTemplate;

import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.service.OntologyModelException;
import io.ontomato.dataengine.service.OntologyRuleDraft;
import io.ontomato.dataengine.service.OntologyRuleSnapshot;
import io.ontomato.dataengine.test.PostgresTestDatabase;

class OntologyRuleCachePostgresTest extends PostgresTestDatabase {
	private static final String DOMAIN = "domain-1";

	@Test
	void startupUpgradesAnExistingUntrackedTableAndStartsItsRevisionAtOne() {
		jdbc.execute("CREATE TABLE json_rule (id VARCHAR(64) PRIMARY KEY, content TEXT)");
		jdbc.update("INSERT INTO json_rule (id, content) VALUES (?, ?)", DOMAIN,
				JSONObject.toJSONString(rule("legacy")));
		JSONRuleDao dao = new JSONRuleDao();
		ReflectionTestUtils.setField(dao, "jdbcTemplate", jdbc);

		dao.initIndex();

		OntologyRuleSnapshot loaded = assertInstanceOf(OntologyRuleSnapshot.class, dao.query(DOMAIN));
		assertEquals(1L, loaded.revision());
		assertEquals("legacy", loaded.getString("datasetdesc"));
	}

	@Test
	void cacheServesOneSnapshotAndRevisionPollingReplacesItAfterAnExternalChange() {
		JSONRuleDao dao = wiredDao();
		dao.initialize(rule("before"), DOMAIN);

		OntologyRuleSnapshot first = assertInstanceOf(OntologyRuleSnapshot.class, dao.query(DOMAIN));
		assertEquals(1L, first.revision());
		assertEquals("before", first.getString("datasetdesc"));
		assertSame(first, dao.query(DOMAIN));

		jdbc.update("UPDATE json_rule SET content = ? WHERE id = ?",
				JSONObject.toJSONString(rule("after")), DOMAIN);
		assertEquals("before", dao.query(DOMAIN).get("datasetdesc"));

		dao.refreshChangedRules();

		OntologyRuleSnapshot refreshed = assertInstanceOf(OntologyRuleSnapshot.class, dao.query(DOMAIN));
		assertEquals(2L, refreshed.revision());
		assertEquals("after", refreshed.getString("datasetdesc"));
		assertNotSame(first, refreshed);
	}

	@Test
	void optimisticWriteRejectsADraftBuiltFromAnOlderRevision() {
		JSONRuleDao dao = wiredDao();
		dao.initialize(rule("before"), DOMAIN);
		OntologyRuleSnapshot original = assertInstanceOf(OntologyRuleSnapshot.class, dao.query(DOMAIN));

		OntologyRuleDraft first = OntologyRuleDraft.copyForUpdate(original);
		first.put("datasetdesc", "first writer");
		dao.save(first, DOMAIN);
		assertEquals(2L, ((OntologyRuleSnapshot) dao.query(DOMAIN)).revision());
		assertEquals("first writer", dao.query(DOMAIN).get("datasetdesc"));

		OntologyRuleDraft stale = OntologyRuleDraft.copyForUpdate(original);
		stale.put("datasetdesc", "stale writer");
		OntologyModelException conflict = assertThrows(OntologyModelException.class,
				() -> dao.save(stale, DOMAIN));

		assertEquals(409, conflict.status());
		assertEquals("ONTOLOGY_MODEL_CHANGED", conflict.code());
		assertEquals("first writer", dao.query(DOMAIN).get("datasetdesc"));
		assertEquals(2L, ((OntologyRuleSnapshot) dao.query(DOMAIN)).revision());
	}

	@Test
	void anotherInstanceRefreshesOnlyAfterItsRevisionPoll() {
		JSONRuleDao writer = wiredDao();
		writer.initIndex();
		writer.initialize(rule("before"), DOMAIN);
		JSONRuleDao reader = new JSONRuleDao();
		ReflectionTestUtils.setField(reader, "jdbcTemplate", jdbc);

		assertEquals(1L, ((OntologyRuleSnapshot) reader.query(DOMAIN)).revision());
		OntologyRuleDraft draft = writer.queryForUpdate(DOMAIN);
		draft.put("datasetdesc", "replica update");
		writer.save(draft, DOMAIN);

		assertEquals("before", reader.query(DOMAIN).get("datasetdesc"));
		reader.refreshChangedRules();
		assertEquals("replica update", reader.query(DOMAIN).get("datasetdesc"));
		assertEquals(2L, ((OntologyRuleSnapshot) reader.query(DOMAIN)).revision());
	}

	@Test
	void disabledCacheNeverServesAStaleSnapshot() {
		JSONRuleDao dao = wiredDao();
		dao.initialize(rule("before"), DOMAIN);
		ReflectionTestUtils.setField(dao, "cacheEnabled", false);

		assertEquals("before", dao.query(DOMAIN).get("datasetdesc"));
		jdbc.update("UPDATE json_rule SET content = ? WHERE id = ?",
				JSONObject.toJSONString(rule("after")), DOMAIN);

		assertEquals("after", dao.query(DOMAIN).get("datasetdesc"));
	}

	@Test
	void rolledBackWriteDoesNotReplaceTheCachedSnapshot() {
		JSONRuleDao dao = wiredDao();
		dao.initialize(rule("before"), DOMAIN);
		TransactionTemplate transaction = new TransactionTemplate(new DataSourceTransactionManager(dataSource));

		assertThrows(IllegalStateException.class, () -> transaction.executeWithoutResult(status -> {
			OntologyRuleDraft draft = dao.queryForUpdate(DOMAIN);
			draft.put("datasetdesc", "rolled back");
			dao.save(draft, DOMAIN);
			assertEquals("rolled back", dao.query(DOMAIN).get("datasetdesc"));
			assertEquals(2L, ((OntologyRuleSnapshot) dao.query(DOMAIN)).revision());
			throw new IllegalStateException("rollback");
		}));

		assertEquals("before", dao.query(DOMAIN).get("datasetdesc"));
		assertEquals(1L, ((OntologyRuleSnapshot) dao.query(DOMAIN)).revision());
	}

	@Test
	void writeIsVisibleToLaterReadsInTheSameTransactionBeforeItCommits() {
		JSONRuleDao dao = wiredDao();
		dao.initialize(rule("before"), DOMAIN);
		TransactionTemplate transaction = new TransactionTemplate(new DataSourceTransactionManager(dataSource));

		transaction.executeWithoutResult(status -> {
			OntologyRuleDraft draft = dao.queryForUpdate(DOMAIN);
			draft.put("datasetdesc", "inside transaction");
			dao.save(draft, DOMAIN);

			OntologyRuleSnapshot current = assertInstanceOf(OntologyRuleSnapshot.class, dao.query(DOMAIN));
			assertEquals(2L, current.revision());
			assertEquals("inside transaction", current.get("datasetdesc"));
		});

		OntologyRuleSnapshot committed = assertInstanceOf(OntologyRuleSnapshot.class, dao.query(DOMAIN));
		assertEquals(2L, committed.revision());
		assertEquals("inside transaction", committed.get("datasetdesc"));
	}

	private JSONRuleDao wiredDao() {
		JSONRuleDao dao = new JSONRuleDao();
		ReflectionTestUtils.setField(dao, "jdbcTemplate", jdbc);
		dao.initIndex();
		return dao;
	}

	private static Map<String, Object> rule(String description) {
		return Map.of(
				"datasetdesc", description,
				"classlist", java.util.List.of("Device"),
				"classDef", java.util.List.of(Map.of(
						"className", "Device",
						"attrs", java.util.List.of(Map.of(
								"name", "id",
								"type", "varchar")))));
	}
}
