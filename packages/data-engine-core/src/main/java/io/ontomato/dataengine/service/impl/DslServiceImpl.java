package io.ontomato.dataengine.service.impl;

import java.util.List;
import java.util.Map;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter.Feature;
import io.ontomato.dataengine.bean.DslExecutionResult;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.dataAdapter.AdapterQueryContext;
import io.ontomato.dataengine.dataAdapter.DataAdapter;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.dataAdapter.DataAdapterUpstreamAuthException;
import io.ontomato.dataengine.dataAdapter.DslContractViolationException;
import static io.ontomato.dataengine.dataAdapter.DslContractViolationException.Code.INVALID_GRAMMAR;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.DataAdapterQueryContexts;
import io.ontomato.dataengine.service.DslService;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.QueryPermissions;
import io.ontomato.dataengine.service.QuerySourceAnalysis;
import io.ontomato.dataengine.service.OntologyInterfaceRegistry;
import io.ontomato.dataengine.util.ErrorText;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.util.DslUtil;
import io.ontomato.dataengine.util.HttpRequestUtil;
import io.ontomato.dataengine.dataAdapter.DslExecutionMode;

@Service
public class DslServiceImpl implements DslService {
	
	@Autowired
    private DataRagConfig dataRagConfig;

	@Autowired
	private DataAdapterRegistry dataAdapterRegistry;
	
	@Autowired
	private BusinessConfigService businessConfigService;
	
	@Autowired
    private AdminService adminService;
	
	
	@Autowired
	private VectorResourceDao vectorResourceDao;

	@Autowired(required = false)
	private DataAdapterQueryContexts adapterQueryContexts;

	@Override
	public Map<String, Object> executeV0(JSONObject dsl, UserDataPermission permission, User user) {
		DslUtil.setRandomTempTableName(dsl);
		BusinessConfig businessConfig = businessConfigService.get(user.getDomainId());
		JSONArray dsls = new JSONArray();
    	dsls.add(dsl);
		Map<String, Object> jsonRule = adminService.getJSONRule(user.getDomainId());
		var definitions = OntologyInterfaceRegistry.readTypes(jsonRule);
		QueryPermissions.restrictRelations(dsl, jsonRule, permission);
		QueryPermissions.resolveTextConditions(dsl, definitions, permission);
		var analysis = QuerySourceAnalysis.fromDsl(
				dsl, definitions, QuerySourceAnalysis.relationships(jsonRule));
		QueryPermissions.authorizeInputs(analysis, permission, definitions);
		Map<String, Object> executionRule = QueryPermissions.visibleRule(
				jsonRule, permission, List.of(), ExecutionTarget.ClassScopeMode.CALLER);
		AdapterQueryContext queryContext = userQueryContext(user, user.getDomainId(), businessConfig.getDataAdapter());
		DslExecutionResult[] results = HttpRequestUtil.executeDsl(
				dataRagConfig,
				dataAdapterRegistry.create(businessConfig, executionRule),
				JSONArray.toJSONString(dsls, Feature.WriteMapNullValue),
				null,
				true,
				executionRule,
				vectorResourceDao,
				permission,
				DslExecutionMode.RAW,
				user.getDomainId(),
				queryContext);
		rethrowUpstreamAuthFailure(results[1]);
		return QueryPermissions.response(results[1].rawResponse(), analysis, permission, false, definitions);
	}

	@Override
	public Map<String, Object> executeV1(JSONObject dsl, UserDataPermission permission, User user) {
		return executeV1(dsl, permission, user, null);
	}

	@Override
	public Map<String, Object> executeV1(JSONObject dsl, UserDataPermission permission, User user,
			AdapterQueryContext queryContext) {
		AdapterQueryContext effective = queryContext != null ? queryContext : userQueryContext(user, user.getDomainId(), null);
		return executeNormalized(dsl, permission, user.getDomainId(), false, null, effective);
	}

    @Override
    public Map<String, Object> executeV1ForDomain(JSONObject dsl, UserDataPermission permission, String domainId) {
        return executeNormalized(dsl, permission, domainId, false, null, null);
    }

    @Override
    public Map<String, Object> executeV1ForDomain(JSONObject dsl, UserDataPermission permission, String domainId,
            AdapterQueryContext queryContext) {
        return executeNormalized(dsl, permission, domainId, false, null, queryContext);
    }

    @Override
    public Map<String, Object> executeInternal(JSONObject dsl, UserDataPermission permission, User user) {
        return executeInternal(dsl, permission, user, null);
    }

    @Override
    public Map<String, Object> executeInternal(JSONObject dsl, UserDataPermission permission, User user,
            AdapterQueryContext queryContext) {
        AdapterQueryContext effective = queryContext != null ? queryContext : userQueryContext(user, user.getDomainId(), null);
        return executeNormalized(dsl, permission, user.getDomainId(), true, null, effective);
    }
	
	@Override
	public List<String> getNodeIds(JSONObject dsl, UserDataPermission permission, User user) {
		JSONObject normalized = normalizeDsl(dsl);
		Map<String, Object> jsonRule = adminService.getJSONRule(user.getDomainId());
		@SuppressWarnings("unchecked")
		List<Map<String, Object>> classDefs = OntologyInterfaceRegistry.readTypes(jsonRule);
		QueryPermissions.restrictRelations(normalized, jsonRule, permission);
		QueryPermissions.resolveTextConditions(normalized, classDefs, permission);
		var analysis = QuerySourceAnalysis.fromDsl(
				normalized, classDefs, QuerySourceAnalysis.relationships(jsonRule));
		QueryPermissions.authorizeInputs(analysis, permission, classDefs);
		Map<String, Object> executionRule = QueryPermissions.visibleRule(
				jsonRule, permission, List.of(), ExecutionTarget.ClassScopeMode.CALLER);
		BusinessConfig businessConfig = businessConfigService.get(user.getDomainId());
		JSONArray dsls = new JSONArray();
		dsls.add(normalized);
		AdapterQueryContext queryContext = userQueryContext(user, user.getDomainId(), businessConfig.getDataAdapter());
		return HttpRequestUtil.getNodeIds(
				dataAdapterRegistry.create(businessConfig, executionRule),
				JSONArray.toJSONString(dsls, Feature.WriteMapNullValue),
				executionRule,
				vectorResourceDao,
				permission,
				user.getDomainId(),
				queryContext);
	}

	/** Request bodies bound by Spring MVC carry nested Map/List values rather than fastjson containers. */
	private static JSONObject normalizeDsl(JSONObject dsl) {
		if (dsl == null) {
			throw new DslContractViolationException(INVALID_GRAMMAR, "answer", "One read DSL object with answer.steps is required");
		}
		JSONObject normalized = JSON.parseObject(JSON.toJSONString(dsl, Feature.WriteMapNullValue));
		if (normalized == null || normalized.getJSONObject("answer") == null) {
			throw new DslContractViolationException(INVALID_GRAMMAR, "answer", "One read DSL object with answer.steps is required");
		}
		JSONArray steps = normalized.getJSONObject("answer").getJSONArray("steps");
		if (steps == null || steps.isEmpty()) {
			throw new DslContractViolationException(INVALID_GRAMMAR, "answer.steps", "DSL steps are required");
		}
		for (Object stepValue : steps) {
			JSONObject step = stepValue instanceof JSONObject obj ? obj : null;
			if (step == null || step.getJSONObject("graph") == null || step.getJSONObject("graph").getJSONArray("patterns") == null) {
				throw new DslContractViolationException(INVALID_GRAMMAR, "answer.steps", "DSL step graph.patterns is required");
			}
		}
		return normalized;
	}

    @Override
    public Map<String, Object> executeGovernedRead(JSONObject query, JSONObject predicate, UserDataPermission permission, User user) {
        return executeGovernedRead(query, predicate, permission, user, null);
    }

    @Override
    public Map<String, Object> executeGovernedRead(JSONObject query, JSONObject predicate, UserDataPermission permission,
            User user, AdapterQueryContext queryContext) {
        AdapterQueryContext effective = queryContext != null ? queryContext : userQueryContext(user, user.getDomainId(), null);
        return executeNormalized(query, permission, user.getDomainId(), true, predicate, effective);
    }

	/** Normalize and execute with the already resolved permission. */
	private Map<String, Object> executeNormalized(JSONObject dsl, UserDataPermission permission, String domainId,
			boolean internal, JSONObject targetPredicate, AdapterQueryContext queryContext) {
		BusinessConfig businessConfig = businessConfigService.get(domainId);
		Map<String, Object> jsonRule = adminService.getJSONRule(domainId);
		JSONArray dsls = new JSONArray();
    	dsls.add(dsl);
		List<Map<String, Object>> classDefs = OntologyInterfaceRegistry.readTypes(jsonRule);
		QueryPermissions.restrictRelations(dsl, jsonRule, permission);
		QueryPermissions.resolveTextConditions(dsl, classDefs, permission);
		var analysis = QuerySourceAnalysis.fromDsl(
				dsl, classDefs, QuerySourceAnalysis.relationships(jsonRule));
		QueryPermissions.authorizeInputs(analysis, permission, classDefs);
		Map<String, Object> executionRule = QueryPermissions.visibleRule(
				jsonRule, permission, List.of(), ExecutionTarget.ClassScopeMode.CALLER);
        if (targetPredicate != null) dsl.getJSONObject("answer").getJSONArray("steps").getJSONObject(0)
                .getJSONObject("graph").getJSONArray("patterns").getJSONObject(0).getJSONArray("objects").getJSONObject(0)
                .put("conditions", JSONObject.of("properties", targetPredicate));
		String dslStr = DslUtil.normalizeClassNames(JSONArray.toJSONString(dsls, Feature.WriteMapNullValue), classDefs);
		DataAdapter timeConditionAdapter = dataAdapterRegistry.create(businessConfig, executionRule);
		dslStr = DslUtil.setConditionTimeColumnToCorrectFormat(dslStr, dataRagConfig.getDslMightTimeFormats(), classDefs, timeConditionAdapter.timeConditionsAsEpochMillis(), timeConditionAdapter.timeConditionZone());
    	
		AdapterQueryContext effectiveContext = DataAdapterQueryContexts.forDomainOrFallback(
				queryContext, domainId, businessConfig.getDataAdapter());
		DslExecutionResult result = HttpRequestUtil.executeDsl(
				dataRagConfig,
				timeConditionAdapter,
				dslStr,
				null,
				true,
				executionRule,
				vectorResourceDao,
				permission,
				DslExecutionMode.OPTIMIZED,
				domainId,
				effectiveContext)[1];
		rethrowUpstreamAuthFailure(result);
		JSONObject dataMap = new JSONObject();
		dataMap.putAll(result.data());
		if (result.failed()) {
			dataMap.put("error", ErrorText.queryError(result.failure().cause()));
		}
		return QueryPermissions.response(dataMap, analysis, permission, internal, classDefs);
	}

	private AdapterQueryContext userQueryContext(User user, String domainId, String adapterType) {
		if (adapterQueryContexts != null && user != null) {
			AdapterQueryContext ctx = adapterQueryContexts.fromUser(user, adapterType);
			if (ctx != null) {
				return ctx;
			}
		}
		return AdapterQueryContext.system(domainId, adapterType);
	}

	private static void rethrowUpstreamAuthFailure(DslExecutionResult result) {
		if (result == null || !result.failed()) {
			return;
		}
		for (Throwable current = result.failure().cause(); current != null; current = current.getCause()) {
			if (current instanceof DataAdapterUpstreamAuthException auth) {
				throw auth;
			}
		}
	}

}
