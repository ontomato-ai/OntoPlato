package io.ontomato.dataengine.dao;

import java.util.HashMap;
import java.util.Iterator;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicBoolean;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.DataAccessException;
import org.springframework.dao.EmptyResultDataAccessException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.ResultSetExtractor;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter.Feature;

import io.ontomato.dataengine.service.OntologyModelService;
import io.ontomato.dataengine.service.OntologyModelException;
import io.ontomato.dataengine.service.OntologyRuleDraft;
import io.ontomato.dataengine.service.OntologyRuleSnapshot;
import io.ontomato.dataengine.util.DslUtil;
import jakarta.annotation.PostConstruct;
import lombok.extern.slf4j.Slf4j;

@Slf4j
@Component("jsonRuleDao")
public class JSONRuleDao {

	@Autowired
	private JdbcTemplate jdbcTemplate;

	@Value("${ONTOMATO_JSON_RULE_CACHE_ENABLED:true}")
	private boolean cacheEnabled = true;

	@Value("${ONTOMATO_JSON_RULE_CACHE_MAX_DOMAINS:256}")
	private int maxCachedDomains = 256;

	private static final String TABLE_NAME = "json_rule";
	private static final String RULE_CHANGED = "ONTOLOGY_MODEL_CHANGED";

	private final ConcurrentHashMap<String, OntologyRuleSnapshot> ruleCache = new ConcurrentHashMap<>();
	private final ConcurrentHashMap<String, Object> domainLocks = new ConcurrentHashMap<>();
	private final AtomicBoolean refreshing = new AtomicBoolean();
	private final Object transactionSnapshotsKey = new Object();

	@PostConstruct
	public void initIndex() {
		jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS " + TABLE_NAME + " ("
				+ "id VARCHAR(64) PRIMARY KEY, "
				+ "content TEXT, "
				+ "revision BIGINT NOT NULL DEFAULT 1, "
				+ "updated_at TIMESTAMPTZ NOT NULL DEFAULT now()"
				+ ")");
		// Existing deployments created the table before revision tracking was added.
		jdbcTemplate.execute("ALTER TABLE " + TABLE_NAME
				+ " ADD COLUMN IF NOT EXISTS revision BIGINT NOT NULL DEFAULT 1");
		jdbcTemplate.execute("ALTER TABLE " + TABLE_NAME
				+ " ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now()");
		jdbcTemplate.execute("""
				CREATE OR REPLACE FUNCTION ontomato_json_rule_bump_revision() RETURNS trigger AS $$
				BEGIN
					IF NEW.content IS DISTINCT FROM OLD.content THEN
						NEW.updated_at := now();
						IF NEW.revision IS NOT DISTINCT FROM OLD.revision OR NEW.revision < OLD.revision THEN
							NEW.revision := OLD.revision + 1;
						END IF;
					END IF;
					RETURN NEW;
				END;
				$$ LANGUAGE plpgsql
				""");
		jdbcTemplate.execute("DROP TRIGGER IF EXISTS ontomato_json_rule_bump_revision ON " + TABLE_NAME);
		jdbcTemplate.execute("CREATE TRIGGER ontomato_json_rule_bump_revision BEFORE UPDATE ON " + TABLE_NAME
				+ " FOR EACH ROW EXECUTE FUNCTION ontomato_json_rule_bump_revision()");
		removeRetiredPermissionFieldMarks();
		log.info(">>>jsonRule table initialization complete");
	}

	/**
	 * Parameterized row permissions no longer require fields to be marked in advance, so the retired
	 * {@code permissionField} attribute key is stripped from stored rules once at startup. Rows without the key
	 * are not touched, so later startups do nothing; each row is rewritten whole, so an interrupted run leaves
	 * only rows that the next startup finishes.
	 */
	void removeRetiredPermissionFieldMarks() {
		List<Map<String, Object>> rows = jdbcTemplate.queryForList(
				"SELECT id, content FROM " + TABLE_NAME + " WHERE content LIKE ?", "%\"permissionField\"%");
		for (Map<String, Object> row : rows) {
			JSONObject jsonRule = JSONObject.parseObject((String) row.get("content"));
			if (!removePermissionFieldMarks(jsonRule)) continue;
			save(jsonRule, (String) row.get("id"));
			log.info("jsonRule retired permissionField marks removed (domainId={})", row.get("id"));
		}
	}

	static boolean removePermissionFieldMarks(JSONObject jsonRule) {
		boolean changed = false;
		List<?> classDefs = jsonRule.getJSONArray("classDef");
		if (classDefs == null) return false;
		for (Object classDef : classDefs) {
			if (!(classDef instanceof JSONObject definition)) continue;
			List<?> attrs = definition.getJSONArray("attrs");
			if (attrs == null) continue;
			for (Object attr : attrs) {
				if (attr instanceof JSONObject attrDef && attrDef.containsKey("permissionField")) {
					attrDef.remove("permissionField");
					changed = true;
				}
			}
		}
		return changed;
	}

	public void save(Map<String, Object> jsonRule, String domainId) {
		String content = JSON.toJSONString(jsonRule, Feature.WriteMapNullValue);
		Long expectedRevision = expectedRevision(jsonRule);
		long revision;
		if (expectedRevision == null) {
			revision = jdbcTemplate.queryForObject(
					"INSERT INTO " + TABLE_NAME + " (id, content, revision, updated_at) VALUES (?, ?, 1, now()) "
							+ "ON CONFLICT (id) DO UPDATE SET content = EXCLUDED.content, "
							+ "revision = " + TABLE_NAME + ".revision + 1, updated_at = now() RETURNING revision",
					Long.class, domainId, content);
		} else {
			Long updated;
			try {
				updated = jdbcTemplate.queryForObject(
						"UPDATE " + TABLE_NAME + " SET content = ?, revision = revision + 1, updated_at = now() "
								+ "WHERE id = ? AND revision = ? RETURNING revision",
						Long.class, content, domainId, expectedRevision);
			} catch (EmptyResultDataAccessException conflict) {
				updated = null;
			}
			if (updated == null) throw revisionConflict(domainId, expectedRevision);
			revision = updated;
		}
		if (cacheEnabled) recordWrite(domainId, OntologyRuleSnapshot.of(revision, jsonRule));
	}

	private static OntologyModelException revisionConflict(String domainId, long expectedRevision) {
		return OntologyModelException.conflict(RULE_CHANGED,
				"The ontology model changed after it was loaded. Reload and retry.",
				Map.of("domainId", domainId, "expectedRevision", expectedRevision));
	}

	public void initialize(Map<String, Object> jsonRule, String domainId) {
		String content = JSON.toJSONString(jsonRule, Feature.WriteMapNullValue);
		List<Long> revisions = jdbcTemplate.query(
				"INSERT INTO " + TABLE_NAME + " (id, content, revision, updated_at) VALUES (?, ?, 1, now()) "
						+ "ON CONFLICT (id) DO NOTHING RETURNING revision",
				(rs, rowNum) -> rs.getLong(1), domainId, content);
		if (!revisions.isEmpty() && cacheEnabled) {
			recordWrite(domainId, OntologyRuleSnapshot.of(revisions.getFirst(), jsonRule));
		}
	}

	public Map<String, Integer> countMetadata(String domainId) {
		return countMetadata(domainId, null, true);
	}

	public Map<String, Integer> countModelMetadata(String domainId, List<String> classScope) {
		return countMetadata(domainId, classScope, false);
	}

	private Map<String, Integer> countMetadata(String domainId, List<String> classScope, boolean namedOnly) {
		return jdbcTemplate.query("""
				WITH rule AS (
					SELECT model.*, ?::text[] AS class_scope, ?::boolean AS named_only
					FROM json_rule
					CROSS JOIN LATERAL jsonb_to_record(content::jsonb) AS model("classDef" jsonb, relationship_rule jsonb)
					WHERE id = ? AND content IS NOT NULL
				), object_types AS (
					SELECT item.value
					FROM rule CROSS JOIN LATERAL jsonb_array_elements(rule."classDef") AS item(value)
					WHERE (NOT rule.named_only OR (jsonb_typeof(item.value->'className') = 'string'
						AND item.value->>'className' ~ '[^[:space:]]'))
						AND (rule.class_scope IS NULL OR item.value->>'className' = ANY(rule.class_scope))
				)
				SELECT (SELECT count(*) FROM object_types) AS object_types,
					(SELECT count(*) FROM object_types o
						CROSS JOIN LATERAL jsonb_array_elements(o.value->'attrs') AS attr(value)
						WHERE NOT rule.named_only OR (jsonb_typeof(attr.value->'name') = 'string'
							AND attr.value->>'name' ~ '[^[:space:]]')) AS attributes,
					(SELECT count(*) FROM jsonb_each(rule.relationship_rule) AS rel(key, value)
						WHERE (NOT rule.named_only OR (jsonb_typeof(rel.value) = 'object' AND (rel.key ~ '[^[:space:]]' OR
							(jsonb_typeof(rel.value->'relationship') = 'string' AND rel.value->>'relationship' ~ '[^[:space:]]'))))
						AND (rule.class_scope IS NULL OR (rel.value->>'fromclass' = ANY(rule.class_scope)
							AND rel.value->>'toclass' = ANY(rule.class_scope)))) AS relationships
				FROM rule
				""", statement -> {
			if (classScope == null) {
				statement.setNull(1, java.sql.Types.ARRAY);
			} else {
				statement.setArray(1, statement.getConnection().createArrayOf("text", classScope.toArray()));
			}
			statement.setBoolean(2, namedOnly);
			statement.setString(3, domainId);
		}, rs -> rs.next() ? Map.of("objectTypes", rs.getInt("object_types"),
				"attributes", rs.getInt("attributes"), "relationships", rs.getInt("relationships")) : null);
	}

	/**
	 * Returns the current cached snapshot. Callers must treat it as read-only and use
	 * {@link #queryForUpdate(String)} before modifying a model.
	 */
	public Map<String, Object> query(String domainId) {
		return snapshot(domainId);
	}

	public OntologyRuleSnapshot snapshot(String domainId) {
		if (!cacheEnabled) return loadSnapshot(domainId);
		Map<String, OntologyRuleSnapshot> transactionSnapshots = transactionSnapshots();
		if (transactionSnapshots != null) {
			OntologyRuleSnapshot bound = transactionSnapshots.get(domainId);
			if (bound != null) return bound;
			OntologyRuleSnapshot loaded = cachedSnapshot(domainId);
			if (loaded != null) transactionSnapshots.put(domainId, loaded);
			return loaded;
		}
		return cachedSnapshot(domainId);
	}

	private OntologyRuleSnapshot cachedSnapshot(String domainId) {
		OntologyRuleSnapshot cached = ruleCache.get(domainId);
		if (cached != null) return cached;
		return loadAndCache(domainId);
	}

	public OntologyRuleDraft queryForUpdate(String domainId) {
		return OntologyRuleDraft.copyForUpdate(query(domainId));
	}

	private OntologyRuleSnapshot loadAndCache(String domainId) {
		Object lock = domainLocks.computeIfAbsent(domainId, ignored -> new Object());
		synchronized (lock) {
			OntologyRuleSnapshot cached = ruleCache.get(domainId);
			if (cached != null) return cached;
			OntologyRuleSnapshot loaded = loadSnapshot(domainId);
			if (loaded != null) cache(domainId, loaded);
			return loaded;
		}
	}

	private OntologyRuleSnapshot loadSnapshot(String domainId) {
		String content;
		long revision;
		try {
			StoredRule stored = jdbcTemplate.queryForObject(
					"SELECT content, revision FROM " + TABLE_NAME + " WHERE id = ?",
					(rs, rowNum) -> new StoredRule(rs.getString(1), rs.getLong(2)), domainId);
			if (stored == null) return null;
			content = stored.content();
			revision = stored.revision();
		} catch (org.springframework.dao.EmptyResultDataAccessException e) {
			return null;
		}
		return decode(content, revision);
	}

	OntologyRuleSnapshot decode(String content, long revision) {
		JSONObject jsonRule = JSONObject.parseObject(content);
		if (jsonRule == null) return null;
		OntologyModelService.normalizeRuleAttributeTypes(jsonRule, false);
		return OntologyRuleSnapshot.of(revision, jsonRule);
	}

	private void cache(String domainId, OntologyRuleSnapshot snapshot) {
		if (maxCachedDomains <= 0) return;
		synchronized (ruleCache) {
			if (!ruleCache.containsKey(domainId) && ruleCache.size() >= maxCachedDomains) {
				Iterator<String> keys = ruleCache.keySet().iterator();
				if (keys.hasNext()) ruleCache.remove(keys.next());
			}
			ruleCache.merge(domainId, snapshot,
					(existing, candidate) -> candidate.revision() < existing.revision() ? existing : candidate);
		}
	}

	private void recordWrite(String domainId, OntologyRuleSnapshot snapshot) {
		Map<String, OntologyRuleSnapshot> transactionSnapshots = transactionSnapshots();
		if (transactionSnapshots != null) transactionSnapshots.put(domainId, snapshot);
		if (!TransactionSynchronizationManager.isSynchronizationActive()) {
			cache(domainId, snapshot);
			return;
		}
		TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
			@Override
			public void afterCommit() {
				cache(domainId, snapshot);
			}
		});
	}

	/**
	 * Snapshots bound to the active transaction give writes inside it read-your-writes
	 * semantics without publishing uncommitted rules to other requests. The binding is
	 * discarded on rollback and suspended independently for REQUIRES_NEW transactions.
	 */
	@SuppressWarnings("unchecked")
	private Map<String, OntologyRuleSnapshot> transactionSnapshots() {
		if (!TransactionSynchronizationManager.isActualTransactionActive()
				|| !TransactionSynchronizationManager.isSynchronizationActive()) {
			return null;
		}
		Map<String, OntologyRuleSnapshot> snapshots =
				(Map<String, OntologyRuleSnapshot>) TransactionSynchronizationManager.getResource(transactionSnapshotsKey);
		if (snapshots != null) return snapshots;
		snapshots = new HashMap<>();
		TransactionSynchronizationManager.bindResource(transactionSnapshotsKey, snapshots);
		TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
			@Override
			public void afterCompletion(int status) {
				if (TransactionSynchronizationManager.hasResource(transactionSnapshotsKey)) {
					TransactionSynchronizationManager.unbindResource(transactionSnapshotsKey);
				}
			}
		});
		return snapshots;
	}

	private static Long expectedRevision(Map<String, Object> jsonRule) {
		return jsonRule instanceof OntologyRuleDraft draft ? draft.expectedRevision() : null;
	}

	/**
	 * Periodically reconciles this process's cache with PostgreSQL revisions. A
	 * failed poll leaves the last complete snapshot in place and retries later.
	 */
	@Scheduled(fixedDelayString = "${ONTOMATO_JSON_RULE_REFRESH_MS:2000}")
	public void refreshChangedRules() {
		if (!cacheEnabled || ruleCache.isEmpty() || !refreshing.compareAndSet(false, true)) return;
		try {
			Map<String, Long> revisions = jdbcTemplate.query(
					"SELECT id, revision FROM " + TABLE_NAME,
					(ResultSetExtractor<Map<String, Long>>) rs -> {
						Map<String, Long> result = new HashMap<>();
						while (rs.next()) result.put(rs.getString(1), rs.getLong(2));
						return result;
					});
			for (String domainId : List.copyOf(ruleCache.keySet())) {
				Long latest = revisions.get(domainId);
				if (latest == null) {
					ruleCache.remove(domainId);
					continue;
				}
				OntologyRuleSnapshot cached = ruleCache.get(domainId);
				if (cached == null || cached.revision() == latest) continue;
				ruleCache.remove(domainId);
				loadAndCache(domainId);
			}
		} catch (DataAccessException unavailable) {
			log.warn("Ontology rule cache revision refresh failed; keeping the last complete snapshots", unavailable);
		} finally {
			refreshing.set(false);
		}
	}

	private record StoredRule(String content, long revision) {}

	/**
	 * The domain's ontomap as data adapters receive it ({@link DslUtil#adapterView}): the one entry through which
	 * code that hands class definitions to an adapter reads a domain's model.
	 */
	public Map<String, Object> adapterView(String domainId) {
		Map<String, Object> jsonRule = query(domainId);
		if (jsonRule == null) {
			throw new IllegalStateException("Ontology rule is not initialized for domain " + domainId);
		}
		return DslUtil.adapterView(jsonRule);
	}
}
