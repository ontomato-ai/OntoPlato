package io.ontomato.dataengine.dao;

import static io.ontomato.dataengine.service.OntologyNeighborFacts.ID_PADDING;

import io.ontomato.dataengine.service.MetricViewBindings;
import java.sql.ResultSet;
import java.sql.SQLException;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.SqlArrayValue;
import org.springframework.stereotype.Component;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter.Feature;
import io.ontomato.dataengine.bean.action.BusinessMeaning;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.bean.function.ReturnDef;
import io.ontomato.dataengine.service.FunctionPackage;

import jakarta.annotation.PostConstruct;
import lombok.extern.slf4j.Slf4j;

@Slf4j
@Component("functionDao")
public class FunctionDao {

	@Autowired
	private JdbcTemplate jdbcTemplate;

	public FunctionDao() {}

	public FunctionDao(JdbcTemplate jdbcTemplate) {
		this.jdbcTemplate = Objects.requireNonNull(jdbcTemplate, "jdbcTemplate is required");
	}

	/** Standalone offline handle over a raw JdbcTemplate (no Spring runtime or background threads). */
	public static FunctionDao fromJdbc(JdbcTemplate jdbcTemplate) {
		return new FunctionDao(jdbcTemplate);
	}

	/** Idempotently ensure the unified function table and columns exist without starting Spring services. */
	public static void ensureSchema(JdbcTemplate jdbcTemplate) {
		fromJdbc(jdbcTemplate).initIndex();
	}

	private static final String TABLE_NAME = "function";

	private static final String COLUMNS = "id, name, origin, description, operation, parameters, return_def, files, code_segments, business_meaning, code_hash, explanation_version, explanation_error, frozen_write_classes, logic, class_names, create_timestamp, modify_timestamp, domain_id, source_artifact, created_by, coauthor_ids, published, scope";

	@PostConstruct
	public void initIndex() {
		jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS " + TABLE_NAME + " ("
				+ "id VARCHAR(64) PRIMARY KEY, "
				+ "name VARCHAR(255), "
				+ "origin VARCHAR(32), "
				+ "description TEXT, "
				+ "operation VARCHAR(64), "
				+ "parameters TEXT, "
				+ "return_def TEXT, "
				+ "files TEXT, "
				+ "code_segments TEXT, "
				+ "business_meaning TEXT, "
				+ "code_hash VARCHAR(64), "
				+ "explanation_version INTEGER, "
				+ "logic TEXT, "
				+ "class_names TEXT, "
				+ "create_timestamp BIGINT, "
				+ "modify_timestamp BIGINT, "
				+ "domain_id VARCHAR(64)"
				+ ")");
		jdbcTemplate.execute("ALTER TABLE " + TABLE_NAME + " ADD COLUMN IF NOT EXISTS files TEXT");
		jdbcTemplate.execute("ALTER TABLE " + TABLE_NAME + " ADD COLUMN IF NOT EXISTS code_segments TEXT");
		jdbcTemplate.execute("ALTER TABLE " + TABLE_NAME + " ADD COLUMN IF NOT EXISTS business_meaning TEXT");
		jdbcTemplate.execute("ALTER TABLE " + TABLE_NAME + " ADD COLUMN IF NOT EXISTS code_hash VARCHAR(64)");
		jdbcTemplate.execute("ALTER TABLE " + TABLE_NAME + " ADD COLUMN IF NOT EXISTS explanation_version INTEGER");
		jdbcTemplate.execute("ALTER TABLE " + TABLE_NAME + " ADD COLUMN IF NOT EXISTS explanation_error TEXT");
		jdbcTemplate.execute("ALTER TABLE " + TABLE_NAME + " ADD COLUMN IF NOT EXISTS frozen_write_classes TEXT");
		jdbcTemplate.execute("ALTER TABLE " + TABLE_NAME + " ADD COLUMN IF NOT EXISTS source_artifact JSONB");
		jdbcTemplate.execute("ALTER TABLE " + TABLE_NAME + " ADD COLUMN IF NOT EXISTS created_by VARCHAR(64)");
		jdbcTemplate.execute("ALTER TABLE " + TABLE_NAME + " ADD COLUMN IF NOT EXISTS coauthor_ids TEXT");
		jdbcTemplate.execute("ALTER TABLE " + TABLE_NAME + " ADD COLUMN IF NOT EXISTS published BOOLEAN NOT NULL DEFAULT TRUE");
        jdbcTemplate.execute("""
                DO $$ BEGIN
                    ALTER TABLE function ADD COLUMN IF NOT EXISTS scope VARCHAR(16) NOT NULL DEFAULT 'domain';
                    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                        WHERE conrelid = 'function'::regclass AND conname = 'function_scope_check') THEN
                        ALTER TABLE function ADD CONSTRAINT function_scope_check
                            CHECK (scope IN ('domain', 'personal')),
                            ADD CONSTRAINT function_personal_check
                            CHECK (scope = 'domain' OR (operation IS NOT NULL AND operation = 'OPERATION_READ' AND published = FALSE AND created_by IS NOT NULL AND created_by <> '' AND (coauthor_ids IS NULL OR coauthor_ids = '[]') AND source_artifact IS NULL));
                    END IF;
                END $$;
                """);
        jdbcTemplate.execute("""
                CREATE INDEX IF NOT EXISTS function_personal_idx
                    ON function (domain_id, created_by, code_hash) WHERE scope = 'personal'
                """);
		jdbcTemplate.execute("CREATE INDEX IF NOT EXISTS idx_" + TABLE_NAME + "_domain_id ON " + TABLE_NAME + "(domain_id)");
		jdbcTemplate.execute("CREATE INDEX IF NOT EXISTS idx_" + TABLE_NAME + "_domain_op_hash ON " + TABLE_NAME + "(domain_id, operation, code_hash)");
		log.info(">>>function table initialization complete");
	}

    public static void requireSupported(Function function, String lang) {
        if (!Function.OPERATION_READ.equals(function.getOperation()) && !Function.OPERATION_WRITE.equals(function.getOperation()))
            throw new IllegalArgumentException("Function.operation: expected OPERATION_READ or OPERATION_WRITE");
        function.setFiles(FunctionPackage.accept(function.getFiles(), function.getParameters(), lang));
        if (function.getParameters() != null) {
            for (var parameter : function.getParameters())
                if (parameter.getType() == null || !Parameter.TYPES.contains(parameter.getType()))
                    throw new IllegalArgumentException("Function.parameters." + parameter.getName() + ".type: received " + parameter.getType() + "; expected one of " + Parameter.TYPES.stream().sorted().toList() + "; boolean parameters are not supported");
            var values = MetricViewBindings.values(function);
            if (Function.OPERATION_READ.equals(function.getOperation())) MetricViewBindings.validateDeclaredValues(function, values);
            else MetricViewBindings.validateValues(function, values);
        }
    }

    public Function save(Function function, String lang) {
        requireSupported(function, lang);
		if (function.getId() == null) {
			function.setId(UUID.randomUUID().toString());
		}
		Long now = System.currentTimeMillis();
		if (function.getCreateTimestamp() == null) {
			function.setCreateTimestamp(now);
		}
		function.setModifyTimestamp(now);

		String classNamesStr = buildClassNamesStr(function);

		int updated = jdbcTemplate.update(
				"INSERT INTO " + TABLE_NAME + " (" + COLUMNS + ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?::jsonb, ?, ?, ?, ?) "
						+ "ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, origin = EXCLUDED.origin, "
						+ "description = EXCLUDED.description, operation = EXCLUDED.operation, "
						+ "parameters = EXCLUDED.parameters, return_def = EXCLUDED.return_def, "
						+ "files = EXCLUDED.files, code_segments = EXCLUDED.code_segments, "
						+ "business_meaning = EXCLUDED.business_meaning, code_hash = EXCLUDED.code_hash, "
						+ "explanation_version = EXCLUDED.explanation_version, explanation_error = EXCLUDED.explanation_error, "
						+ "frozen_write_classes = EXCLUDED.frozen_write_classes, "
						+ "logic = EXCLUDED.logic, class_names = EXCLUDED.class_names, "
						+ "create_timestamp = EXCLUDED.create_timestamp, modify_timestamp = EXCLUDED.modify_timestamp, "
						+ "domain_id = EXCLUDED.domain_id, source_artifact = EXCLUDED.source_artifact, "
						+ "created_by = COALESCE(function.created_by, EXCLUDED.created_by), "
						+ "coauthor_ids = COALESCE(EXCLUDED.coauthor_ids, function.coauthor_ids), published = EXCLUDED.published "
						+ "WHERE function.domain_id IS NOT DISTINCT FROM EXCLUDED.domain_id AND function.scope = 'domain' AND EXCLUDED.scope = 'domain'",
				function.getId(), function.getName(), function.getOrigin(), function.getDescription(),
				function.getOperation(),
				JSON.toJSONString(function.getParameters(), Feature.WriteMapNullValue),
				JSON.toJSONString(function.getReturnDef(), Feature.WriteMapNullValue),
				function.getFiles() == null ? null : JSON.toJSONString(function.getFiles(), Feature.WriteMapNullValue),
				function.getCodeSegments() == null ? null : JSON.toJSONString(function.getCodeSegments(), Feature.WriteMapNullValue),
				function.getBusinessMeaning() == null ? null : JSON.toJSONString(function.getBusinessMeaning(), Feature.WriteMapNullValue),
				function.getCodeHash(),
				function.getExplanationVersion(),
				function.getExplanationError(),
				function.getFrozenWriteClasses() == null ? null : JSON.toJSONString(function.getFrozenWriteClasses()),
				function.getLogic(), classNamesStr,
				function.getCreateTimestamp(), function.getModifyTimestamp(), function.getDomainId(),
                function.getSourceArtifact() == null ? null : JSON.toJSONString(function.getSourceArtifact()),
                function.getCreatedBy(),
                function.getCoauthorIds() == null ? null : JSON.toJSONString(function.getCoauthorIds()),
                function.isPublished(), function.getScope());
		if (updated == 0)
			throw new IllegalArgumentException("Function ID '" + function.getId() + "' belongs to another domain");
		return function;
	}

	public int updateExplanation(
			String id,
			String domainId,
			JSONArray codeSegments,
			BusinessMeaning businessMeaning,
			ReturnDef returnDef,
			String codeHash,
			Integer explanationVersion) {
		return updateExplanation(
				id, domainId, codeSegments, businessMeaning, returnDef, null, codeHash, explanationVersion);
	}

	public int updateExplanation(
			String id,
			String domainId,
			JSONArray codeSegments,
			BusinessMeaning businessMeaning,
			ReturnDef returnDef,
			String classNames,
			String codeHash,
			Integer explanationVersion) {
		return jdbcTemplate.update(
				"UPDATE " + TABLE_NAME
						+ " SET code_segments = ?, business_meaning = ?, return_def = COALESCE(?, return_def), "
						+ "class_names = COALESCE(?, class_names), "
						+ "code_hash = ?, explanation_version = ?, explanation_error = NULL, modify_timestamp = ? "
						+ "WHERE scope = 'domain' AND id = ? AND domain_id = ?",
				codeSegments == null ? null : JSON.toJSONString(codeSegments, Feature.WriteMapNullValue),
				businessMeaning == null ? null : JSON.toJSONString(businessMeaning, Feature.WriteMapNullValue),
				returnDef == null ? null : JSON.toJSONString(returnDef, Feature.WriteMapNullValue),
				classNames,
				codeHash,
				explanationVersion,
				System.currentTimeMillis(),
				id,
				domainId);
	}

	public int updateExplanationError(String id, String domainId, String errorMessage) {
		return jdbcTemplate.update(
				"UPDATE " + TABLE_NAME + " SET explanation_error = ?, modify_timestamp = ? WHERE scope = 'domain' AND id = ? AND domain_id = ?",
				errorMessage,
				System.currentTimeMillis(),
				id,
				domainId);
	}

	/** Freeze (non-null list, possibly empty) or clear (null) a write Function's publish-time write class scope. */
	public int freezeWriteClasses(String id, String domainId, List<String> writeClasses) {
		return jdbcTemplate.update(
				"UPDATE " + TABLE_NAME + " SET frozen_write_classes = ?, modify_timestamp = ? WHERE scope = 'domain' AND id = ? AND domain_id = ?",
				writeClasses == null ? null : JSON.toJSONString(writeClasses),
				System.currentTimeMillis(),
				id,
				domainId);
	}

	/** Backfill only code segments after commit when the file hash is unchanged, leaving sourceAnalysis untouched. */
	public int updateCodeSegmentsOnly(String id, String domainId, String expectedCodeHash, JSONArray codeSegments) {
		if (codeSegments == null || codeSegments.isEmpty()) return 0;
		return jdbcTemplate.update(
				"UPDATE " + TABLE_NAME
						+ " SET code_segments = ?, modify_timestamp = ? "
						+ "WHERE scope = 'domain' AND id = ? AND domain_id = ? AND code_hash = ? AND (code_segments IS NULL OR code_segments = '')",
				JSON.toJSONString(codeSegments, Feature.WriteMapNullValue),
				System.currentTimeMillis(),
				id,
				domainId,
				expectedCodeHash);
	}

	public List<Function> queryExecutableByDomain(String domainId) {
		return jdbcTemplate.query(
				"SELECT " + COLUMNS + " FROM " + TABLE_NAME
						+ " WHERE scope = 'domain' AND domain_id = ? AND operation IN (?, ?) ORDER BY modify_timestamp DESC",
				(rs, rowNum) -> mapRow(rs),
				domainId,
				Function.OPERATION_READ,
				Function.OPERATION_WRITE);
	}

	public static String buildClassNamesStr(Function function) {
		return buildClassNamesStr(function.getParameters(), function.getReturnDef(),
				Function.OPERATION_WRITE.equals(function.getOperation())
						? io.ontomato.dataengine.service.impl.ABCProgramServiceImpl.writeClassScope(function)
						: List.of());
	}

	public static String buildClassNamesStr(List<Parameter> parameters, ReturnDef returnDef) {
		return buildClassNamesStr(parameters, returnDef, List.of());
	}

	public static String buildClassNamesStr(List<Parameter> parameters, ReturnDef returnDef, List<String> writeClasses) {
		Set<String> classNames = new HashSet<String>();
		if (parameters != null) {
			for (Parameter parameter : parameters) {
				if (parameter.getClassNames() != null && parameter.getClassNames().size() > 0) {
					classNames.addAll(parameter.getClassNames());
				}
			}
		}
		if (returnDef != null && returnDef.getClassNames() != null) {
			classNames.addAll(returnDef.getClassNames());
		}
		if (writeClasses != null) {
			classNames.addAll(writeClasses);
		}
		StringBuilder sb = new StringBuilder(",");
		for (String className : classNames) {
			sb.append(className).append(",");
		}
		return sb.toString();
	}

	public void updateCoauthors(String id, String domainId, List<String> coauthorIds) {
		jdbcTemplate.update(
				"UPDATE " + TABLE_NAME + " SET coauthor_ids = ?, modify_timestamp = ? WHERE scope = 'domain' AND id = ? AND domain_id = ?",
				JSON.toJSONString(coauthorIds == null ? List.of() : coauthorIds), System.currentTimeMillis(), id, domainId);
	}

	public void delete(String id) {
		jdbcTemplate.update("DELETE FROM " + TABLE_NAME + " WHERE scope = 'domain' AND id = ?", id);
	}

	public void lock(String id) {
		jdbcTemplate.queryForList("SELECT id FROM function WHERE id=? FOR UPDATE", String.class, id);
	}

	public Function findReadyExplanationByCodeHash(
			String domainId, String operation, String codeHash, int explanationVersion) {
		if (domainId == null || domainId.isBlank() || operation == null || operation.isBlank()
				|| codeHash == null || codeHash.isBlank()) {
			return null;
		}
		List<Function> candidates = jdbcTemplate.query(
				"SELECT " + COLUMNS + " FROM " + TABLE_NAME
						+ " WHERE scope = 'domain' AND domain_id = ? AND operation = ? AND code_hash = ? AND explanation_version = ?"
						+ " ORDER BY CASE WHEN code_segments IS NOT NULL AND code_segments <> '' AND code_segments <> '[]' THEN 0 ELSE 1 END,"
						+ " modify_timestamp DESC NULLS LAST LIMIT 5",
				(rs, rowNum) -> mapRow(rs),
				domainId, operation, codeHash, explanationVersion);
		for (Function candidate : candidates) {
			if (FunctionPackage.isExplanationReady(candidate)) {
				return candidate;
			}
		}
		return null;
	}

	public Function queryById(String id) {
		Function function = null;
		try {
			List<Function> list = jdbcTemplate.query(
					"SELECT " + COLUMNS + " FROM " + TABLE_NAME + " WHERE scope = 'domain' AND id = ?",
					(rs, rowNum) -> mapRow(rs), id);
			if (!list.isEmpty()) {
				function = list.get(0);
			}
		} catch (Exception e) {
			log.error(e.getMessage(), e);
		}
		return function;
	}

    public Function queryPersonal(String id, String domain, String owner) {
        return org.springframework.dao.support.DataAccessUtils.singleResult(jdbcTemplate.query(
                "SELECT " + COLUMNS + " FROM function WHERE scope = 'personal' AND id = ? AND domain_id = ? AND created_by = ?",
                (rs, row) -> mapRow(rs), id, domain, owner));
    }

	public Map<String, Function> queryByIds(Set<String> ids) {
		Map<String, Function> functions = new HashMap<>();
		if (ids.isEmpty()) return functions;
		var rows = jdbcTemplate.query("SELECT " + COLUMNS + " FROM " + TABLE_NAME + " WHERE scope = 'domain' AND id = ANY (?)",
				statement -> statement.setArray(1, statement.getConnection().createArrayOf("varchar", ids.toArray())),
				(rs, rowNum) -> mapRow(rs));
		for (Function function : rows) functions.put(function.getId(), function);
		return functions;
	}

	public List<Function> queryList(String operation, String className, String domainId) {
		List<Function> functions = new ArrayList<Function>();
		try {
			StringBuilder whereSql = new StringBuilder("scope = 'domain'");
			List<Object> params = new ArrayList<>();
			if (operation != null && !"".equals(operation.trim())) {
				whereSql.append(" AND operation = ?");
				params.add(operation.trim());
			}
			if (className != null && !"".equals(className.trim())) {
				whereSql.append(" AND class_names LIKE ?");
				params.add("%," + className.trim() + ",%");
			}
			if (domainId != null && !"".equals(domainId.trim())) {
				whereSql.append(" AND domain_id = ?");
				params.add(domainId.trim());
			}

			functions = jdbcTemplate.query(
					"SELECT " + COLUMNS + " FROM " + TABLE_NAME + " WHERE " + whereSql + " ORDER BY modify_timestamp DESC",
					(rs, rowNum) -> mapRow(rs), params.toArray());
		} catch (Exception e) {
			log.error(e.getMessage(), e);
		}
		return functions;
	}

	public List<Function> queryReadCandidates(String domainId) {
		return jdbcTemplate.query("SELECT id, operation, domain_id, created_by, coauthor_ids, published, scope FROM " + TABLE_NAME + " WHERE scope = 'domain' AND domain_id = ?",
				(rs, rowNum) -> mapReadFacts(rs), domainId);
	}

	public List<Function> queryReadCandidates(String domainId, String id) {
		return jdbcTemplate.query(
				"SELECT id, name, operation, domain_id, created_by, coauthor_ids, published, scope FROM " + TABLE_NAME + " WHERE scope = 'domain' AND domain_id = ? AND id = ?",
				(rs, rowNum) -> {
					var function = mapReadFacts(rs);
					function.setName(rs.getString("name"));
					return function;
				}, domainId, id);
	}

	public record ObjectTypeReferences(Function definition, List<String> classNames) {}

	public List<Function> queryReadCandidates(String domainId, Set<String> ids) {
		if (ids.isEmpty()) return List.of();
		return jdbcTemplate.query(
				"SELECT id, name, operation, domain_id, created_by, coauthor_ids, published, scope FROM " + TABLE_NAME + " WHERE scope = 'domain' AND domain_id = ? AND id = ANY (?)",
				(rs, rowNum) -> {
					var function = mapReadFacts(rs);
					function.setName(rs.getString("name"));
					return function;
				}, domainId, new SqlArrayValue("varchar", ids.toArray()));
	}

	public List<ObjectTypeReferences> objectTypeReferences(String domainId, String centerId, boolean outgoing) {
		var sql = """
				SELECT id, name, operation, domain_id, created_by, coauthor_ids, published, scope, refs.class_ids
				FROM function
				CROSS JOIN LATERAL (
					SELECT ARRAY(
						SELECT btrim(ref, ?) FROM jsonb_array_elements_text(jsonb_path_query_array(
							jsonb_build_array(return_def::jsonb) ||
								COALESCE(NULLIF(parameters::jsonb, 'null'::jsonb), '[]'::jsonb),
							'$[*].classNames[*] ? (@.type() == "string")'
						)) AS names(ref)
					) AS class_ids
				) refs
				WHERE scope = 'domain' AND domain_id = ? AND
				""" + (outgoing ? "id = ?" : "? = ANY (refs.class_ids)") + " ORDER BY modify_timestamp DESC";
		return jdbcTemplate.query(sql, (rs, row) -> {
			var function = mapReadFacts(rs);
			function.setName(rs.getString("name"));
			var classes = outgoing ? List.of((String[]) rs.getArray("class_ids").getArray()).stream()
					.filter(id -> !id.isEmpty()).distinct().toList() : List.of(centerId);
			return new ObjectTypeReferences(function, classes);
		}, ID_PADDING, domainId, centerId);
	}

	public long countByIds(String domainId, List<String> ids) {
		return jdbcTemplate.queryForObject("SELECT COUNT(*) FROM " + TABLE_NAME + " WHERE scope = 'domain' AND domain_id = ? AND id = ANY (?)",
				Long.class, domainId, new SqlArrayValue("varchar", ids.toArray()));
	}

	private Function mapReadFacts(ResultSet rs) throws SQLException {
		Function function = new Function();
		function.setId(rs.getString("id"));
		function.setOperation(rs.getString("operation"));
		function.setDomainId(rs.getString("domain_id"));
		function.setCreatedBy(rs.getString("created_by"));
		function.setCoauthorIds(JSON.parseArray(rs.getString("coauthor_ids"), String.class));
		function.setPublished(rs.getBoolean("published"));
        function.setScope(rs.getString("scope"));
		return function;
	}

	private Function mapRow(ResultSet rs) throws SQLException {
		Function function = mapReadFacts(rs);
		function.setName(rs.getString("name"));
		function.setOrigin(rs.getString("origin"));
		function.setDescription(rs.getString("description"));
		String parameters = rs.getString("parameters");
		function.setParameters(parameters == null ? null : JSONArray.parseArray(parameters, Parameter.class));
		String returnDef = rs.getString("return_def");
		function.setReturnDef(returnDef == null ? null : JSONObject.parseObject(returnDef, ReturnDef.class));
		String files = rs.getString("files");
		function.setFiles(files == null ? null : JSONArray.parseArray(files, FunctionFile.class));
		String codeSegments = rs.getString("code_segments");
		function.setCodeSegments(codeSegments == null ? null : JSONArray.parseArray(codeSegments));
		String businessMeaning = rs.getString("business_meaning");
		function.setBusinessMeaning(businessMeaning == null ? null : JSONObject.parseObject(businessMeaning, BusinessMeaning.class));
		function.setCodeHash(rs.getString("code_hash"));
		function.setExplanationVersion(rs.getObject("explanation_version") == null ? null : rs.getInt("explanation_version"));
		function.setExplanationError(rs.getString("explanation_error"));
		String frozenWriteClasses = rs.getString("frozen_write_classes");
		function.setFrozenWriteClasses(frozenWriteClasses == null ? null : JSONArray.parseArray(frozenWriteClasses, String.class));
        function.setSourceArtifact(JSON.parseObject(rs.getString("source_artifact")));
		function.setLogic(rs.getString("logic"));
		function.setCreateTimestamp(rs.getObject("create_timestamp") == null ? null : rs.getLong("create_timestamp"));
		function.setModifyTimestamp(rs.getObject("modify_timestamp") == null ? null : rs.getLong("modify_timestamp"));
		return function;
	}

}
